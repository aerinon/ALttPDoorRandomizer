import itertools
import types
from collections import deque, defaultdict
from typing import Optional, Deque, Tuple

from BaseClasses import DoorType, Door, CrystalBarrier, RegionType
from DungeonGenerator import ExplorationState, blind_boss_unavail
from KeyDoorShuffle import KeyCounter
from KeyDoorShuffle import find_big_chest_locations, open_a_door, important_location
from KeyDoorShuffle import expand_key_state, create_key_counters, initial_key_state
from source.dungeon.DropPortals import is_drop_portal
from source.dungeon.KeyPlacement import create_exhaustive_placement_rules
from Regions import dungeon_events
from source.dungeon.DungeonStitcherV2 import special_big_key_doors

# events a self-locked key may cut off: what they open is also open another way (Ice Block Drop: Cane of Somaria).
# Every other event, and every prize and boss, keeps a door from counting as self-locking.
self_lock_ignored_events = {'Ice Block Drop'}


def _make_subset_key_layout(key_layout, filtered_start_regions):
    """Proxy for key_layout with filtered start_regions; mutable fields are fresh scratch objects. These layouts
    answer for futures in which the player can enter every lobby listed."""
    proxy = types.SimpleNamespace()
    proxy.start_regions = filtered_start_regions
    proxy.found_doors = set()       # scratch
    proxy.event_starts = key_layout.event_starts
    proxy.flat_prop = key_layout.flat_prop
    proxy.sector = key_layout.sector
    proxy.proposal = key_layout.proposal

    kl_proxy = types.SimpleNamespace()
    kl_proxy.bk_doors = set()              # scratch
    kl_proxy.dungeon = key_layout.key_logic.dungeon
    kl_proxy.small_key_name = key_layout.key_logic.small_key_name
    kl_proxy.bk_name = key_layout.key_logic.bk_name
    proxy.key_logic = kl_proxy

    proxy.max_chests = key_layout.max_chests
    return proxy


class NewKeyLogic(object):

    def __init__(self):
        self.bk_regions = set()
        self.bk_locations = set()
        self.bk_restricted = set()
        self.bk_doors = set()
        self.big_chest_allowed_big_key = False

        self.fast_logic = False
        self.region_key_reqs = {}
        self.location_key_reqs = {}

        self.key_spheres = defaultdict(list)   # number of keys to a list of spheres accessible by the amt of keys
        self.sphere_map = {}
        self.door_minimums = []

        self.blind_boss_restriction = False
        self.attic_required = False
        self.maiden_required = False

        # Calculated or cached data
        self.relevant_regions = []
        self.relevant_locations = []
        self.layout_regions = []  # every region in any key-door state
        self.layout_locations = []  # every location in any key-door state
        self.can_reach_cache = {}
        self.crystal_cache = {}  # cache key -> {region: crystal bits every terminal sphere reached it in}
        self.crystal_switch_reachable = {}

        # Portal accessibility data
        self.start_regions = []       # [(start_region, gateway_region), ...] — lobby + first OW-connected dungeon region
        self.portal_subset_cache = {} # {frozenset(start_regions): NewKeyLogic} — lazily built logics per lobby set
        self.futures_cache = {}
        self.lobby_cover = None      # lobby -> lobbies its keyless exploration enters in the start crystal state
        self._key_layout = None       # stored for lazy subset rebuild
        self._world = None
        self._player = None

    def get_relevant_regions_and_locations(self):
        if self.relevant_regions or self.relevant_locations:
            return self.relevant_regions, self.relevant_locations

        # fallback
        self._build_relevant_regions_and_locations()

        return self.relevant_regions, self.relevant_locations

    def _build_relevant_regions_and_locations(self):
        regions = set()
        locations = set()
        for sphere_list in self.key_spheres.values():
            for sphere in sphere_list:
                regions.update(sphere.regions)
                locations.update(sphere.locations)
        self.relevant_regions = list(regions)
        self.relevant_locations = list(locations)

    def _get_accessible_portals(self, state, player):
        """Returns frozenset of portals whose gateway region is in rrp, or None if no filtering is needed."""
        if not self.start_regions:
            return None  # portal data not precomputed (fast_logic path)
        if len(self.start_regions) == 1:
            return None  # single portal — no filtering needed
        rrp = state.reachable_regions[player]
        accessible = frozenset(sr for sr, gw in self.start_regions if gw in rrp)
        return accessible

    def _lobby_cover(self):
        if self.lobby_cover is None:
            lobbies = [sr for sr, _ in self.start_regions]
            self.lobby_cover = {}
            for lobby in lobbies:
                state, _ = initial_key_state(_make_subset_key_layout(self._key_layout, [lobby]), self._world,
                                             self._player)
                self.lobby_cover[lobby] = frozenset(sr for sr in lobbies if sr in state.visited_orange)
        return self.lobby_cover

    def _class_of(self, lobby):
        """Lobbies that enter each other without keys start the same exploration; one stands for them all."""
        cover = self._lobby_cover()
        return min((other for other in cover[lobby] if lobby in cover[other]), key=lambda r: r.name)

    def _canonical_lobbies(self, lobbies):
        """The fewest lobbies starting the same exploration: a lobby another one enters without keys adds nothing."""
        cover = self._lobby_cover()
        reps = {self._class_of(lobby) for lobby in lobbies}
        return frozenset(r for r in reps if not any(r in cover[other] for other in reps if other is not r))

    def _lobby_logic(self, lobbies):
        """The logic for a future in which exactly these lobbies can be entered."""
        if lobbies is None:
            return self
        lobbies = self._canonical_lobbies(lobbies)
        if lobbies == self._canonical_lobbies(sr for sr, _ in self.start_regions):
            return self
        if lobbies in self.portal_subset_cache:
            return self.portal_subset_cache[lobbies]

        key_layout = self._key_layout
        world = self._world
        player = self._player

        filtered_starts = [sr for sr in key_layout.start_regions if sr in lobbies]
        subset_layout = _make_subset_key_layout(key_layout, filtered_starts)
        counters = create_key_counters(subset_layout, world, player)

        subset_logic = NewKeyLogic()
        # bk state is portal-independent — copy from parent
        subset_logic.bk_regions = self.bk_regions
        subset_logic.bk_locations = self.bk_locations
        subset_logic.bk_doors = self.bk_doors
        subset_logic.blind_boss_restriction = self.blind_boss_restriction
        subset_logic.attic_required = self.attic_required
        subset_logic.maiden_required = self.maiden_required
        # start_regions left empty — subset logic never recurses

        _build_spheres_for_counters(subset_logic, counters, subset_layout, world, player)

        self.portal_subset_cache[lobbies] = subset_logic
        return subset_logic

    def _lobby_futures(self, accessible):
        """Every lobby set the player can still grow into: supersets of the accessible lobbies. Some lobby is always
        entered, so with none accessible yet the futures are all non-empty lobby sets."""
        if accessible is None:
            return [None]  # a single lobby: nothing to choose
        # futures differ only in the lobbies that start a different exploration, so enumerate those
        cover = self._lobby_cover()
        entered = frozenset(r for lobby in accessible for r in cover[lobby])
        rest = sorted({self._class_of(sr) for sr, _ in self.start_regions if sr not in entered}, key=lambda r: r.name)
        futures = {self._canonical_lobbies(accessible | frozenset(extra)) for k in range(len(rest) + 1)
                   for extra in itertools.combinations(rest, k)}
        return sorted((lobbies for lobbies in futures if lobbies), key=lambda f: sorted(r.name for r in f))

    @staticmethod
    def _key_futures(cache_key, small_locations, big_location, state, dungeon_logic, player):
        """The key inputs the player can grow into: a big key that exists but is neither held nor at a dungeon
        location (placed elsewhere, or not placed yet) may be obtained before any later visit. It counts toward waste
        through the held future, never toward progress, which the not-held future keeps."""
        smalls_in_hand, big_in_hand, small_loc_name_set, big_loc_name, placing_spot = cache_key
        futures = [(cache_key, small_locations, big_location)]
        if not big_in_hand and big_location is None:
            if state.world.get_dungeon(dungeon_logic.dungeon, player).big_key is not None:
                futures.append(((smalls_in_hand, True, small_loc_name_set, None, placing_spot), small_locations, None))
        return futures

    def _futures(self, state, dungeon_logic, player, accessible):
        """(logic, reachable regions, reachable locations) for every future; what is guaranteed now is what every
        future guarantees, so the answer only grows as the player gains keys, the big key, the prize or lobbies."""
        cache_key, small_locations, big_location = self.build_cache_key(state, dungeon_logic, player)
        key_futures = self._key_futures(cache_key, small_locations, big_location, state, dungeon_logic, player)
        memo = (cache_key, accessible, len(key_futures))
        if memo not in self.futures_cache:
            results = []
            for lobbies in self._lobby_futures(accessible):
                logic = self._lobby_logic(lobbies)
                for future_key, future_smalls, future_big in key_futures:
                    if future_key not in logic.can_reach_cache:
                        logic.calculate_reachability(future_key, future_smalls, future_big, dungeon_logic, player)
                    regions, locations = logic.can_reach_cache[future_key]
                    results.append((logic, regions, locations, logic.crystal_cache[future_key]))
            self.futures_cache[memo] = results
        return self.futures_cache[memo], cache_key

    def build_cache_key(self, state, dungeon_logic, player):
        # within one state the answer changes only with these: its keys held, its checked locations (which only
        # grow) and the placement it names
        memo_key = (id(self), player, state.prog_items[dungeon_logic.small_key_name, player],
                    state.prog_items[dungeon_logic.bk_name, player], state.prog_items['Small Key (Universal)', player],
                    len(state.locations_checked),
                    tuple(map(id, state.placing_locations)) if state.placing_items and state.placing_locations else None)
        memo = state.key_cache_memo
        if memo_key not in memo:
            memo[memo_key] = self._build_cache_key(state, dungeon_logic, player)
        return memo[memo_key]

    def _build_cache_key(self, state, dungeon_logic, player):
        sk_name = dungeon_logic.small_key_name
        bk_name = dungeon_logic.bk_name
        # parameters from state
        smalls_in_hand = state.prog_items[sk_name, player]
        big_in_hand = True if state.prog_items[bk_name, player] > 0 else False

        # a key inside the dungeon is credited where it lies, collected or not: a careless player may waste the keys
        # they hold before reaching it, so only keys from outside count as held from the start
        regions, locations = self.get_relevant_regions_and_locations()
        small_locations, big_location = [], None
        small_loc_name_set, big_loc_name = set(), None
        # the standard escape's universal key (make_custom_item_pool puts it in an escape chest or the Secret Passage)
        # opens escape doors like the drops do; no other universal key is reachable before the escape ends
        world = state.world
        escape_universal = (world.keyshuffle[player] == 'universal' and world.mode[player] == 'standard'
                            and dungeon_logic.dungeon == 'Hyrule Castle')
        if escape_universal:
            smalls_in_hand += state.prog_items['Small Key (Universal)', player]
        for loc in self.layout_locations or locations:
            if loc.item is None or loc.item.player != player:
                continue
            if loc.item.name == sk_name or (escape_universal and loc.item.name == 'Small Key (Universal)'):
                small_locations.append(loc)
                small_loc_name_set.add(loc.name)
                if loc in state.locations_checked:
                    smalls_in_hand -= 1
            elif loc.item.name == bk_name:
                big_location, big_loc_name, big_in_hand = loc, loc.name, False
        small_loc_name_set = frozenset(small_loc_name_set)

        # the location this dungeon's small key is being placed at, if known - only it can be a self-locking spot
        placing_spot = None
        if state.placing_items and state.placing_locations:
            placing_spot = next((loc for item, loc in state.placing_locations
                                 if item.name == sk_name and item.player == player), None)

        cache_key = (smalls_in_hand, big_in_hand, small_loc_name_set, big_loc_name, placing_spot)
        return cache_key, small_locations, big_location

    def can_reach(self, entrance, state, dungeon_logic, player):
        accessible = self._get_accessible_portals(state, player)
        if accessible is not None:
            # the lobby this entrance leads into is accessible while the entrance is being evaluated
            accessible = accessible | frozenset(sr for sr, gw in self.start_regions
                                                if entrance.connected_region in (sr, gw, _arrival_region(sr)))
        results, _ = self._futures(state, dungeon_logic, player, accessible)
        # in every future the connected region must be reachable, and a locked door needs a key in hand to waste unless
        # it is self-locking in that future's logic
        held = state.prog_items[dungeon_logic.small_key_name, player] > 0
        return all(entrance.connected_region in regions and (entrance.name not in logic.door_minimums or held)
                   for logic, regions, _, _ in results)

    def query_reachability(self, state, dungeon_logic, player):
        results, _ = self._futures(state, dungeon_logic, player, self._get_accessible_portals(state, player))
        regions, locations = set(results[0][1]), set(results[0][2])
        for _, more_regions, more_locations, _ in results[1:]:
            regions &= more_regions
            locations &= more_locations
        return regions, locations

    def query_guarantee(self, state, dungeon_logic, player):
        """Guaranteed regions, each with the crystal bits every future guarantees there (Null where they disagree)."""
        results, _ = self._futures(state, dungeon_logic, player, self._get_accessible_portals(state, player))
        crystals = dict(results[0][3])
        for _, _, _, more in results[1:]:
            crystals = {region: bits & more[region] for region, bits in crystals.items() if region in more}
        return crystals

    # notes, smalls_in_hand can include some of the small_locations, small_locations may have been checked already - this affects cache_key
    # perhaps we should always start at the root sphere, skipping ahead can be problematic if you have enough keys, but not the big key to reach those later spheres
    def calculate_reachability(self, cache_key, small_locations, big_location, dungeon_logic, player):
        smalls_in_hand, big_in_hand, small_loc_name_set, big_loc_name, placing_spot = cache_key
        sphere_list = self.key_spheres[0] # start at root sphere
        # filter to those applicable for current big key status
        sphere_list = [s for s in sphere_list if s.key_counter.big_key_opened == big_in_hand
                       or (big_in_hand and not s.bk_child_sphere and not s.key_counter.big_key_opened)]
        terminal_spheres = []
        visited_spheres = {(s, big_in_hand) for s in  sphere_list}
        queue = deque([(s, smalls_in_hand, big_in_hand, small_locations) for s in sphere_list])
        while len(queue) > 0:
            sphere, unspent_keys, current_big, small_locations_left = queue.popleft()
            accessible_locations = sphere.get_accessible_locations()
            # check if big key is in an accessible location
            big_key_grabbable = not current_big and big_location is not None and big_location in accessible_locations
            # check if we can traverse to a bk_child_sphere
            big_key_openable = current_big and sphere.bk_child_sphere is not None
            if big_key_grabbable or big_key_openable:
                next_sphere = sphere.bk_child_sphere if sphere.bk_child_sphere else sphere
                if (next_sphere, True) not in visited_spheres:
                    visited_spheres.add((next_sphere, True))
                    queue.append((next_sphere, unspent_keys, True, small_locations_left))
                continue  # even if the sphere is visited, we don't continue processing it
            # check if there are small keys in accessible locations
            # need to account for keys found in previous iteration to not double count keys
            # a big chest opens only with the big key in hand
            smalls_to_grab = [loc for loc in small_locations_left if loc in accessible_locations
                              and (current_big or '- Big Chest' not in loc.name)]
            can_spend_key = unspent_keys + len(smalls_to_grab) > 0
            if can_spend_key and sphere.child_sphere:
                next_sphere_list = [n for n in sphere.child_sphere
                                    if (n.key_counter.big_key_opened == current_big
                                    or (current_big and not sphere.bk_child_sphere and not n.key_counter.big_key_opened))
                                    and (n, current_big) not in visited_spheres]
                if next_sphere_list:
                    keys_gained = len(smalls_to_grab)
                    keys_spent = 1 if (unspent_keys > 0 or keys_gained > 0) else 0
                    next_unspent_keys = unspent_keys + keys_gained - keys_spent
                    next_small_locs = [loc for loc in small_locations_left if loc not in smalls_to_grab]
                    for next_sphere in next_sphere_list:
                        visited_spheres.add((next_sphere, current_big))
                        queue.append((next_sphere, next_unspent_keys, current_big, next_small_locs))
                continue  # even if no spheres are added, we don't continue processing it

            # can't advance - terminal. If no key is left, the key being placed may lie behind the door it opens (the
            # only new location there): that spot alone is granted, nothing else beyond the door
            granted = None
            if placing_spot is not None and unspent_keys + len(smalls_to_grab) == 0:
                for next_sphere in sphere.self_locking_child_spheres:
                    if ({loc for loc in next_sphere.locations.difference(sphere.locations)
                         if loc.name not in self_lock_ignored_events} == {placing_spot}
                            and (placing_spot.item is None or (placing_spot.item.name == dungeon_logic.small_key_name
                                                               and placing_spot.item.player == player))):
                        granted = placing_spot
                        break
            terminal_spheres.append((sphere, granted))
        if not terminal_spheres:
            raise Exception('No terminal spheres found - logic failure in NewKeyLogic')

        # collect all reachable regions and locations
        reachable_regions = set.intersection(*(set(sphere.regions) for sphere, _ in terminal_spheres))
        reachable_locations = set.intersection(*(set(sphere.locations) | ({granted} if granted else set())
                                                 for sphere, granted in terminal_spheres))

        self.restrict_blind(reachable_regions, reachable_locations)

        # cache the result
        self.can_reach_cache[cache_key] = (reachable_regions, reachable_locations)
        crystals = {}
        for region in reachable_regions:
            bits = CrystalBarrier.Either
            for sphere, _ in terminal_spheres:
                bits &= sphere.crystal_bits(region)
            crystals[region] = bits
        self.crystal_cache[cache_key] = crystals


    def restrict_blind(self, reachable_regions, reachable_locations):
        if self.blind_boss_restriction:
            # remove regions and locations that require attic or maiden if not met
            restricted_locations = [loc for loc in reachable_locations if loc.name in ["Thieves' Town - Boss", "Thieves' Town - Prize"]]
            if restricted_locations:
                attic_missing, maiden_missing = False, False
                if self.attic_required:
                    attic_missing = not any(r.name == "Thieves Attic Window" for r in reachable_regions)
                if self.maiden_required:
                    maiden_missing = not any(r.name == "Thieves Blind's Cell Interior" for r in reachable_regions)
                if attic_missing or maiden_missing:
                    for loc in restricted_locations:
                        if loc in reachable_locations:
                            reachable_locations.remove(loc)

    # analyze crystal switch bypasses
    def detect_crystal_switch_bypass(self, key_layout, world, player):
        # Detect cases where crystal switches can be reached to bypass blue barriers.
        for key_count in range(len(key_layout.proposal) + 1):
            for big_key_state in [False, True]:
                self._analyze_crystal_reachability(key_count, big_key_state, key_layout, world, player)

    # Analyze if crystal switches can bypass blue barriers for a given key count.
    def _analyze_crystal_reachability(self, key_count, big_key_state, key_layout, world, player):

        # Build cache key for this scenario
        crystal_cache_key = (key_count, big_key_state)

        # Get normally reachable regions with this key count
        normal_regions = self._get_reachable_regions_with_keys(key_count, big_key_state, key_layout, player)

        # Find crystal switches in reachable regions
        crystal_switches = self._find_crystal_switches_in_regions(normal_regions)

        # if there are cs regions, then there is nothing left to check, crystal switch is reachable
        # or if there are no blue barriers in these regions, then no need to check further
        if crystal_switches or not self._any_blue_barrier_entrances(normal_regions):
            return

        # Find blue barrier islands not currently reachable
        blue_islands = self._find_blue_barrier_islands(normal_regions)

        if blue_islands:
            # todo: Mark these islands as potentially reachable via crystal switch
            self.crystal_switch_reachable[crystal_cache_key] = blue_islands

    # Get regions reachable with a specific number of keys and big key state.
    def _get_reachable_regions_with_keys(self, key_count, big_key_state, key_layout, player):
        # Build a cache key similar to normal reachability
        cache_key = (key_count, big_key_state, frozenset(), None, None)

        # Use existing reachability logic but with empty small locations
        self.calculate_reachability(cache_key, [], None, key_layout.key_logic, player)

        reachable_regions, _ = self.can_reach_cache[cache_key]
        return reachable_regions

    @staticmethod
    def _find_crystal_switches_in_regions(regions):
        crystal_switches = []
        for region in regions:
            if region.crystal_switch:
                crystal_switches.append(region)
        return crystal_switches

    @staticmethod
    def _any_blue_barrier_entrances(regions):
        for region in regions:
            if any(ent.door and ent.door.crystal == CrystalBarrier.Blue and ent.parent_region in regions
                   for ent in region.entrances):
                return True
        return False

    # Find regions that are only accessible through blue barriers.
    @staticmethod
    def _find_blue_barrier_islands(reachable_regions):
        blue_islands = [] # list of tuple, the first element is a list of regions, the second is a list of entrances
        candidate_islands = [] # list of tuple, the first element is a list of regions, the second is a list of entrances
        unknown_region_map = defaultdict(list)  # dict of regions list of dependent islands
        island_region_map = {}  # dict of region to island it belongs to
        non_islands_regions = set()
        # for repeatability for now, could test by randomization
        queue = deque(sorted(list(reachable_regions), key=lambda r: r.name))

        while len(queue) > 0:
            region = queue.popleft()
            possible_entrances = [ent for ent in region.entrances if ent.parent_region in reachable_regions]
            # first check if this connects to an overworld region
            if any(ent.parent_region.type.is_overworld for ent in region.entrances):
                non_islands_regions.add(region)
                if region in unknown_region_map:
                    NewKeyLogic.clean_up_islands(candidate_islands, island_region_map, non_islands_regions, region, unknown_region_map)
                continue
            blue_barriers = [ent for ent in possible_entrances if ent.door and ent.door.crystal == CrystalBarrier.Blue]
            connected_regions = [ent.parent_region for ent in possible_entrances if ent not in blue_barriers]  # non-blue
            if any(r in non_islands_regions for r in connected_regions):
                non_islands_regions.add(region)
                if region in unknown_region_map:
                    NewKeyLogic.clean_up_islands(candidate_islands, island_region_map, non_islands_regions, region, unknown_region_map)
                continue
            if len(connected_regions) == 0 and len(blue_barriers) > 0:
                # definitely a blue barrier island region
                new_island = BlueIsland([region], blue_barriers, connected_regions)
                blue_islands.append(new_island)
                continue
            # unknown at this time, could be a blue barrier island or not
            # find all potential islands that could connect to this region
            islands_to_merge = list(unknown_region_map[region])
            more_to_merge = [island_region_map[r] for r in connected_regions if r in island_region_map and island_region_map[r] not in islands_to_merge]
            if more_to_merge:
                islands_to_merge.extend(more_to_merge)
            if not islands_to_merge:
                # if no match create new island
                new_island = BlueIsland([region], blue_barriers, connected_regions)
                candidate_islands.append(new_island)
                for r in connected_regions:
                    unknown_region_map[r].append(new_island)
                island_region_map[region] = new_island
            else:
                del unknown_region_map[region]
                region_set = {region}
                barrier_set = set(blue_barriers)
                unknown_set = set(connected_regions)
                for island in islands_to_merge:
                    region_set.update(island.regions)
                    unknown_set.difference_update(island.regions)
                    barrier_set.update(island.blue_barriers)
                    unknown_refs = [r for r in island.unknown_regions if r != region and r not in islands_to_merge]
                    unknown_set.update(unknown_refs)
                    if island in candidate_islands:
                        candidate_islands.remove(island)
                    for r in unknown_refs:
                        if island in unknown_region_map[r]:
                            unknown_region_map[r].remove(island)
                new_island = BlueIsland(list(region_set), list(barrier_set), list(unknown_set))
                candidate_islands.append(new_island)
                for r in region_set:
                    island_region_map[r] = new_island
                for r in unknown_set:
                    unknown_region_map[r].append(new_island)

        blue_islands.extend(candidate_islands) # what is left must be real islands
        return blue_islands

    @staticmethod
    def clean_up_islands(candidate_islands, island_region_map, non_islands_regions, region, unknown_region_map):
        for island in unknown_region_map[region]:
            non_islands_regions.update(island.regions)
            for r in island.regions:
                del island_region_map[r]
            for r in island.unknown_regions:
                unknown_region_map[r].remove(island)
            candidate_islands.remove(island)  # island is invalid


class BlueIsland(object):

    def __init__(self, regions, blue_barriers, open_list):
        self.regions = regions
        self.blue_barriers = blue_barriers
        self.unknown_regions = open_list


class KeySphere(object):

    def __init__(self, code):
        self.code = code
        self.regions = set()
        self.locations = set()
        self.segment_set = set()  # segments that make up this sphere, their codes
        self.key_counter = None
        self.child_sphere = []
        self.bk_child_sphere = None

        self.self_locking_child_spheres = []

        self.accessible_locations = None
        self.crystal_map = None

    def crystal_bits(self, region):
        """The crystal states this sphere's exploration reached the region in: Blue, Orange, Either or Null."""
        if self.crystal_map is None:
            explored = self.key_counter.state_ref
            self.crystal_map = defaultdict(int)
            for visited in explored.visited_blue:
                self.crystal_map[visited] |= CrystalBarrier.Blue
            for visited in explored.visited_orange:
                self.crystal_map[visited] |= CrystalBarrier.Orange
        return self.crystal_map.get(region, CrystalBarrier.Null)

    def get_accessible_locations(self):
        if self.accessible_locations is None:
            self.accessible_locations = list(self.locations)
        return self.accessible_locations


def uses_fast_key_logic(proposal, world, player):
    """Large layouts skip enumerating key counters, which grow exponentially with the key doors."""
    return world.key_logic_algorithm[player] == 'strict' or len(proposal) > 8


def analyze_dungeon(key_layout, world, player):
    key_layout.key_logic.reset()
    key_logic = key_layout.key_logic
    key_logic.new_logic = NewKeyLogic()
    for door in key_layout.proposal:
        if isinstance(door, tuple):
            key_logic.sm_doors[door[0]] = door[1]
            key_logic.sm_doors[door[1]] = door[0]
        else:
            if door.dest and door.type != DoorType.SpiralStairs:
                key_logic.sm_doors[door] = door.dest
                key_logic.sm_doors[door.dest] = door
            else:
                key_logic.sm_doors[door] = None

    start_state = determine_big_key_logic(key_layout, world, player)
    # universal keys come from shops, except during the standard escape, which uses Hyrule Castle's own key drops
    if world.keyshuffle[player] == 'universal' and (world.mode[player] != 'standard'
                                                   or key_layout.sector.name != 'Hyrule Castle'):
        return

    if uses_fast_key_logic(key_layout.proposal, world, player):
        determine_small_key_logic_fast(key_layout, start_state, world, player)

    else:
        # this is more granular and accurate - for lower key counts
        determine_small_key_logic_exhaustive(key_layout, world, player)

        # Analyze crystal switch bypass opportunities after exhaustive key spheres are built
        key_logic.new_logic.detect_crystal_switch_bypass(key_layout, world, player)

        bk_restrictions = key_layout.key_logic.new_logic.bk_restricted
        # newest algo
        create_exhaustive_placement_rules(key_layout, bk_restrictions, world, player)


def determine_big_key_logic(key_layout, world, player):
    key_layout.found_doors.clear()
    flat_proposal = key_layout.flat_prop
    state = ExplorationState(dungeon=key_layout.sector.name)
    state.init_zelda_event_doors(key_layout.event_starts, player)
    if world.doorShuffle[player] == 'vanilla':
        builder = world.dungeon_layouts[player][key_layout.sector.name]
        state.key_locations = len(builder.key_door_proposal) - builder.key_drop_cnt
    else:
        builder = world.dungeon_layouts[player][key_layout.sector.name]
        state.key_locations = max(0, builder.total_keys - builder.key_drop_cnt)
    state.big_key_special = False
    for region in key_layout.sector.regions:
        for location in region.locations:
            if location.forced_big_key():
                state.big_key_special = True
    for region in key_layout.start_regions:
        state.visit_region(region, key_checks=True)
        state.add_all_doors_check_keys(region, flat_proposal, world, player)
    expand_key_state(state, flat_proposal, world, player)
    start_state = state.copy()

    # expand the state without opening big key doors
    while len(state.small_doors) > 0:
        door = state.small_doors[-1]  # this is because open_a_door removes it from the list
        open_a_door(door.door, state, flat_proposal, world, player)
        expand_key_state(state, flat_proposal, world, player)

    # determine which regions & locations are locked by the big key
    big_chest_allowed_big_key = world.accessibility[player] != 'locations'
    for region in key_layout.sector.regions:
        key_layout.all_locations.update(region.locations)
        free_locations = {l: None for l in region.locations if not important_location(l, world, player)
                          and not l.forced_item and l.name not in dungeon_events}
        key_layout.all_chest_locations.update(free_locations)
        blind_restricted = [loc for loc in free_locations.keys() if blind_boss_unavail(loc, state.found_locations, world, player)]
        key_layout.key_logic.new_logic.bk_locations.update(blind_restricted)
        if not state.visited_at_all(region):
            key_layout.key_logic.new_logic.bk_regions.add(region)
            for loc in region.locations:
                key_layout.key_logic.new_logic.bk_locations.add(loc)
                if important_location(loc, world, player):
                    big_chest_allowed_big_key = False
        for ext in region.exits:
            if ext.door and ext.door.bigKey:
                key_layout.key_logic.new_logic.bk_doors.add(ext)

    if world.accessibility[player] != 'none':
        bk_restricted_set = key_layout.key_logic.new_logic.bk_locations.union(find_big_chest_locations(key_layout.all_chest_locations))
        if len(bk_restricted_set) > 1:
            big_chest_allowed_big_key = False
    # a big chest always needs the big key; the flag only says whether it may hold the big key itself
    key_layout.key_logic.new_logic.big_chest_allowed_big_key = big_chest_allowed_big_key
    key_layout.key_logic.new_logic.bk_locations.update(find_big_chest_locations(key_layout.all_chest_locations))

    if key_layout.proposed_bk_restrictions is not None:
        key_layout.key_logic.new_logic.bk_restricted.update(key_layout.proposed_bk_restrictions)
    return start_state


def determine_small_key_logic_fast(key_layout, start_state, world, player):
    state = start_state.copy()
    key_value = len(key_layout.proposal)

    # expand the state without opening small key doors
    while len(state.big_doors) > 0:
        open_a_door(state.big_doors[0].door, state, key_layout.flat_prop, world, player)
        expand_key_state(state, key_layout.flat_prop, world, player)

    # determine which regions & locations are locked by small keys
    new_logic = key_layout.key_logic.new_logic
    new_logic.fast_logic = True
    for region in key_layout.sector.regions:
        if not state.visited_at_all(region):
            new_logic.region_key_reqs[region] = key_value
            for loc in region.locations:
                new_logic.location_key_reqs[loc] = key_value
    # every small key goes before any key door: where the big key isn't needed if they fit, else the big key goes
    # before any key door too and small keys may use what it opens
    chests = set(key_layout.all_chest_locations)
    front = {loc for region in key_layout.sector.regions if start_state.visited_at_all(region)
             for loc in region.locations}
    front_spots = chests.intersection(front).difference(new_logic.bk_locations)
    fixed_keys = sum(1 for loc in front if loc.forced_item and loc.forced_item.name == key_layout.key_logic.small_key_name)
    extras = calc_extras(key_value, key_layout.key_logic.dungeon, world, player)
    if len(front_spots) >= key_value + extras - fixed_keys:
        key_layout.key_logic.sm_restricted.update(chests.difference(front_spots))
    else:
        new_logic.bk_restricted.update(chests.difference(front))


def calc_extras(amount_needed, dungeon_name, world, player):
    extras = 0
    if ('Hyrule Castle' in dungeon_name and world.mode[player] == 'standard'
            and world.doorShuffle[player] not in ['vanilla', 'basic']):
        extras = amount_needed // 5
    return extras


def _arrival_region(start_region):
    """Where Link stands on entering by start_region: a Drop Portal's landing, else the start itself."""
    return start_region.exits[0].connected_region if is_drop_portal(start_region) else start_region


def _find_gateway_region(start_region):
    """Walk back from start_region to find the first region with a direct OW entrance."""
    visited = {start_region}
    queue = deque([start_region])
    while queue:
        region = queue.popleft()
        if any(ext.parent_region.type in (RegionType.LightWorld, RegionType.DarkWorld)
               for ext in region.entrances):
            return region
        for ext in region.entrances:
            pr = ext.parent_region
            if pr not in visited and pr.type == RegionType.Dungeon:
                visited.add(pr)
                queue.append(pr)
    return start_region  # fallback — no OW entrance found, use start_region itself


def determine_small_key_logic_exhaustive(key_layout, world, player):
    if key_layout.key_counters is None:
        key_layout.key_counters = create_key_counters(key_layout, world, player)
    counters = key_layout.key_counters
    for counter in counters.values():
        key_layout.all_chest_locations.update(counter.free_locations)
        key_layout.item_locations.update(counter.free_locations)
        key_layout.item_locations.update(counter.key_only_locations)
        key_layout.item_locations.update([l for l in counter.other_locations if l.forced_big_key()])
        key_layout.all_locations.update(key_layout.item_locations)
        key_layout.all_locations.update(counter.other_locations)
    new_logic = key_layout.key_logic.new_logic
    _build_spheres_for_counters(new_logic, counters, key_layout, world, player)

    # Store data needed for lazy portal-subset rebuilds
    new_logic.start_regions = [(sr, _find_gateway_region(sr)) for sr in key_layout.start_regions]
    new_logic._key_layout = key_layout
    new_logic._world = world
    new_logic._player = player


def _build_spheres_for_counters(new_logic, counters, key_layout, world, player):
    """Build the key sphere graph onto new_logic. Does not update key_layout location sets."""
    new_logic.door_minimums = [door.name for door in key_layout.flat_prop]
    complete_region_set = set()
    complete_location_set = set()
    self_locking_doors = set()

    code, root = next((code, key_counter) for code, key_counter in counters.items()
                       if key_counter.used_keys == 0 and not key_counter.big_key_opened)
    queue: Deque[Tuple[str, KeyCounter, Optional[KeySphere]]] = deque([(code, root, None)])
    while len(queue) > 0:
        code, key_counter, parent_sphere = queue.popleft()

        if code in new_logic.sphere_map:
            sphere = new_logic.sphere_map[code]
            if world.accessibility[player] != 'locations':
                self_locking_doors.update(detect_self_locks(sphere, parent_sphere, key_layout))
        else:
            sphere = KeySphere(code)
            sphere.key_counter = key_counter

            sphere_regions = set(key_counter.state_ref.visited_orange + key_counter.state_ref.visited_blue)
            sphere.regions = sphere_regions
            sphere.locations = {loc for region in sphere_regions for loc in region.locations}

            new_logic.sphere_map[code] = sphere
            new_logic.key_spheres[key_counter.used_keys].append(sphere)
            complete_region_set.update(sphere_regions)
            complete_location_set.update(sphere.locations)

            if world.accessibility[player] != 'locations':
                self_locking_doors.update(detect_self_locks(sphere, parent_sphere, key_layout))

        skip = False
        if parent_sphere:
            if not parent_sphere.key_counter.big_key_opened and key_counter.big_key_opened:
                parent_sphere.bk_child_sphere = sphere
            elif parent_sphere.key_counter.used_keys < key_counter.used_keys:
                if sphere in parent_sphere.child_sphere:  # unsure if I should de-dudup logically equivalent spheres here or not
                    skip = True
                else:
                    parent_sphere.child_sphere.append(sphere)

        if skip:
            continue
        bk_checked = key_counter.big_key_opened
        open_door_set = set(key_counter.open_doors)
        for child_door in key_counter.child_doors:
            if not bk_checked and (child_door.bigKey or child_door.name in special_big_key_doors):
                bk_code = '1' + code[1:]
                if bk_code in counters:
                    bk_checked = True
                    queue.append((bk_code, counters[bk_code], sphere))
            elif child_door in key_layout.flat_prop:
                if child_door.dest in key_layout.flat_prop and child_door.type != DoorType.SpiralStairs:
                    child_open_set = open_door_set.union({child_door, child_door.dest})
                else:
                    child_open_set = open_door_set.union({child_door})
                small_code = sphere_id(key_counter.big_key_opened, child_open_set, key_layout.flat_prop)
                if small_code in counters:
                    queue.append((small_code, counters[small_code], sphere))

    new_logic.relevant_regions = list(complete_region_set)
    new_logic.relevant_locations = list(complete_location_set)
    new_logic.layout_regions = list({region for counter in counters.values()
                                     for region in itertools.chain(counter.state_ref.visited_orange,
                                                                   counter.state_ref.visited_blue)})
    new_logic.layout_locations = list({loc for counter in counters.values()
                                       for loc in itertools.chain(counter.free_locations, counter.key_only_locations,
                                                                  counter.other_locations)})
    new_logic.door_minimums = [d for d in new_logic.door_minimums if all(d != self_locking.name for self_locking in self_locking_doors)]

    if key_layout.sector.name == "Thieves Town":
        blind_boss = world.get_dungeon("Thieves Town", player).boss.name == 'Blind'
        if blind_boss:
            new_logic.blind_boss_restriction = True
            if "Thieves Attic Window" in key_layout.sector.region_set():
                new_logic.attic_required = True
            if "Thieves Blind's Cell Interior" in key_layout.sector.region_set():
                new_logic.maiden_required = True


def detect_self_locks(sphere, parent_sphere, key_layout):
    self_locking_doors = []
    # detect self-locking spheres
    if not parent_sphere:
        return self_locking_doors
    child_door_diff = [d for d in sphere.key_counter.child_doors if d not in parent_sphere.key_counter.child_doors]
    if len(child_door_diff) == 0:
        child_only_locs = sphere.locations.difference(parent_sphere.locations)
        other_locations = {loc for loc in sphere.key_counter.other_locations
                           if loc not in parent_sphere.key_counter.other_locations
                           and loc.name not in self_lock_ignored_events}
        if len(other_locations) > 0:
            # if the child sphere has other locations, it can't be self-locking
            return self_locking_doors
        child_only_locs = {loc for loc in child_only_locs
                           if loc.forced_item is None and loc.name not in self_lock_ignored_events}
        if len(child_only_locs) == 1:
            # must only be one door small key door difference
            door_diff = [s for s in sphere.key_counter.open_doors if s not in parent_sphere.key_counter.open_doors]
            door_diff_cnt = sum(1 for dp in key_layout.proposal
                                if (isinstance(dp, tuple) and (dp[0] in door_diff or dp[1] in door_diff)
                                    or (isinstance(dp, Door) and dp in door_diff)))
            if door_diff_cnt == 1 and sphere not in parent_sphere.self_locking_child_spheres:
                parent_sphere.self_locking_child_spheres.append(sphere)
                self_locking_doors.extend(door_diff)
    return self_locking_doors


def sphere_id(bk_flag, open_door_set, flat_proposal):
    s_id = '1' if bk_flag else '0'
    for d in flat_proposal:
        s_id += '1' if d in open_door_set else '0'
    return s_id





