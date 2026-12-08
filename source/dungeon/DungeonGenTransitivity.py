import heapq
import itertools
import logging
import time

from collections import deque, defaultdict, Counter
from enum import Enum

from BaseClasses import CrystalBarrier, Direction, DoorType, Hook
from Utils import flatten

from source.dungeon.DungeonGenerationCommon import hanger_from_door, hook_from_door, hanger_key, hook_key, can_connect
from source.dungeon.DungeonGenerationCommon import crystal_allows, pit_barrier
from source.dungeon.DungeonGenerationCommon import is_boss_trap, is_blind_escort_door, GenerationException
from source.dungeon.DungeonGenSectorDesc import CrystalConstraint, SimpleExplorationState
from source.dungeon import TransitivityModel as transitivity_model
from source.dungeon.DropPortals import drop_parent_region, is_drop_portal, is_escape_builder, landing_only_by_hole
from source.dungeon.DropPortals import portal_overworld_side, sector_drop_portals

logger = logging.getLogger('tlogger')
# for handler in logger.handlers[:]:
#     logger.removeHandler(handler)
# handler = logging.FileHandler('transitivity.log')
# handler.setLevel(logging.DEBUG)
# logger.addHandler(handler)


class TransitivitySolution:
    def __init__(self, state, c_info, considered_doors):
        self.state = state
        self.c_info = c_info
        self.considered_doors = considered_doors


def do_transitivity_check(builder, sector_list, flags, initial_connections=None):
    return find_transitivity_solution(builder, sector_list, flags, initial_connections) is not None


def find_transitivity_solution(builder, sector_list, flags, initial_connections=None):
    solution = do_transitivity_check_main(builder, sector_list, flags, initial_connections=initial_connections, greedy=True)
    if solution is not None:
        return solution
    return do_transitivity_check_main(builder, sector_list, flags, initial_connections=initial_connections)


def do_transitivity_check_main(builder, sector_list, flags, initial_connections=None, greedy=False):
    start_time = time.process_time()
    if initial_connections is None:
        initial_connections = []
    all_outstanding_doors = []
    for s in sector_list:
        all_outstanding_doors.extend(s.outstanding_doors)
    if len(all_outstanding_doors) == 0:
        return TransitivitySolution(Transitivity([], [], []), None, [])

    # clear out neutral constraints - a n/s neutral might be needed as a portal (todo: could result in a false negative)
    c_info = ConstraintInfo(builder, sector_list, initial_connections, flags)
    if c_info.unreachable_landings:
        return None  # rooms reached only through a hole that is no way in
    if any(b not in c_info.door_matches.get(a, []) and a not in c_info.door_matches.get(b, [])
           for a, b in initial_connections):
        return None  # a pin the pairing rules exclude, e.g. a destination portal on a door nothing else reaches
    neutral_constraints = [x for x in c_info.constraints if x.type == ConstraintType.Neutral]
    neutral_checks = []
    for c in neutral_constraints:
        if any(d.portalAble or (not d.portalAble and d.direction == Direction.South) for d in c.doors):
            continue
        all_outstanding_doors = [x for x in all_outstanding_doors if x not in c.doors]
        c_info.door_matches = {other: matches for other, matches in c_info.door_matches.items() if other not in c.doors}
        for other, matches in c_info.door_matches.items():
            c_info.door_matches[other] = [x for x in matches if x not in c.doors]
        neutral_checks.extend(c.doors)
    satisfied = True
    for d in neutral_checks:
        if not any(can_connect(d, door) or can_connect(door, d) for door in all_outstanding_doors):
            satisfied = False
            break
    if not satisfied:
        return None
    unsatisfied_constraints = [x for x in c_info.constraints if x.type != ConstraintType.Neutral]
    # neutral_constraints = [x for x in c_info.constraints if x.type == ConstraintType.Neutral]

    # initialize portals
    t = Transitivity(all_outstanding_doors, unsatisfied_constraints, initial_connections)
    visited, seen = set(), set()
    for sector in c_info.init_portals:
        t.append_sector_free(sector, c_info)
    for fall in c_info.drop_starts + sorted(c_info.free_hooks, key=lambda d: d.name):
        if fall in t.remaining_doors:  # a hole is entered from the overworld, which resets the crystals
            t.remaining_doors.remove(fall)
            t.unconnected_doors[fall] = CrystalBarrier.Orange
    initial_options = t.find_connectable_doors(c_info)
    tiebreaker = itertools.count()
    queue = []
    for conn in initial_options:
        init_t = t.connect_door(conn, c_info)
        # check completion before pruning: a complete state is never impossible
        if init_t.is_complete(c_info):
            return TransitivitySolution(init_t, c_info, all_outstanding_doors)  # that was easy
        if not seen_before(init_t, c_info, seen) and not init_t.now_impossible(c_info, visited):
            priority = init_t.priority()
            visited.add(frozenset(init_t.connection_map.items()))
            heapq.heappush(queue, (priority, -next(tiebreaker), init_t))
    iterations = 0
    budget = MODEL_BUDGET if transitivity_model.available() else ITERATION_CAP
    while queue:
        iterations += 1
        if iterations > budget:
            if not transitivity_model.available():
                logger.warning(f"Sector List: {','.join(s.sector_key() for s in sector_list)}")
                raise GenerationException("Transitivity check took more than 20k iteration.")
            # the model has the final say: a proof of no solution, or a wiring the engine accepts
            state = transitivity_model.decide(t, c_info, initial_connections)
            return TransitivitySolution(state, c_info, all_outstanding_doors) if state is not None else None
        priority_prev, ignored, current = heapq.heappop(queue)
        # logger.debug(f'TStats: Iteration {iterations}, Priority {priority_prev}, Depth {len(current.door_path)}, Constraints {len(current.unsatisfied_constraints)}')
        new_options = current.find_connectable_doors(c_info)
        if greedy and len(new_options) > 1:
            new_options = new_options[-1:]
        for conn in new_options:
            new_t = current.connect_door(conn, c_info)
            # check completion before pruning: a complete state is never impossible
            if new_t.is_complete(c_info):
                ttl_time = time.process_time() - start_time
                if iterations > 10000 or ttl_time > 2:
                    logger.warning(f'Transitivity check took {iterations} iterations in {ttl_time}s for "true" result')
                    logger.debug(f"Sector List: {','.join(s.sector_key() for s in sector_list)}")
                return TransitivitySolution(new_t, c_info, all_outstanding_doors)
            if not seen_before(new_t, c_info, seen) and not new_t.now_impossible(c_info, visited):
                priority = new_t.priority()
                new_t_key = frozenset(new_t.connection_map.items())
                visited.add(new_t_key)
                heapq.heappush(queue, (priority, -next(tiebreaker), new_t))
    ttl_time = time.process_time() - start_time
    if iterations > 10000 or ttl_time > 2:
        logger.warning(f'Transitivity check took {iterations} iterations in {ttl_time}s for "false" result')
        logger.debug(f"Sector List: {','.join(s.sector_key() for s in sector_list)}")
    return None


ITERATION_CAP = 20000
MODEL_BUDGET = 500  # with the model available, a search this long hands the check to it
SATURATED = (CrystalBarrier.Either, CrystalBarrier.Both)


def seen_before(t, c_info, seen):
    """States with the same key have the same futures, so only the first is searched."""
    key = search_key(t, c_info)
    if key in seen:
        return True
    seen.add(key)
    return False


def search_key(t, c_info):
    """What a state's future reads: the open doors, the colors doors were reached in, the unmet constraints, and the
    wiring while it can still matter (see live_wiring)."""
    return (frozenset(t.remaining_doors), frozenset(t.unconnected_doors.items()),
            frozenset(map(id, t.unsatisfied_constraints)), t.crystal_switch_included,
            frozenset(t.door_states.items()), live_wiring(t, c_info),
            primary_portal_possible(t.connection_map, c_info, complete=True))


def live_wiring(t, c_info):
    """The path and big key checks walk the connections until they are met (both only grow with more connections);
    crystal propagation walks them as long as a color can still spread, which needs a source of Blue."""
    if not t.wiring_settled:
        t.wiring_settled = (all(c.satisfied(t.connection_map) for c in c_info.path_checks)
                            and (c_info.big_key is None or c_info.big_key.satisfied(t.connection_map)))
    if not t.wiring_settled or c_info.blue_possible:
        return frozenset(t.connection_map.items())
    states = t.door_states
    return frozenset((a, b) for a, b in t.connection_map.items() if a not in states or b not in states)


def crystal_bits(state):
    """Blue = 1, Orange = 2; Null behaves as Orange."""
    if state in [CrystalBarrier.Either, CrystalBarrier.Both]:
        return 3
    return 1 if state == CrystalBarrier.Blue else 2


def is_one_way(door):
    return door.type in [DoorType.Hole, DoorType.Warp, DoorType.Terminal]


class ConstraintInfo:
    def __init__(self, builder, sector_list, initial_connections, flags):
        self.sector_list = sector_list
        self.constraints = []
        self.switch_doors = []
        self.init_portals = []
        self.dependent_portals = {}
        self.dependent_lookup = {}
        self.door_sector_map = {}
        self.shape_map = {}
        self.flags = flags
        self.builder = builder
        self.restricted_doors = {}
        # the stitcher gives each room at most one portal lobby (link_portal_candidate)
        self.portal_rooms = {p.door.roomIndex for s in sector_list for p in s.portals
                             if p.door is not None and not p.door.traversal_only and p.door.roomIndex >= 0}
        for init in initial_connections:
            self.restricted_doors[init[0]] = init[1]
            self.restricted_doors[init[1]] = init[0]
        # a pinned lobby is linked whatever else is planned, so its room is taken for every other lobby
        self.pinned_lobbies = {a.roomIndex: a for pin in initial_connections for a, b in (pin, pin[::-1])
                               if b.traversal_only and not a.traversal_only and a.roomIndex >= 0}
        for s in sector_list:
            if (s.portals and any(not p.destination for p in s.portals)) or 'Sewer Access Portal' in s.region_set():
                if s.portals and all(p.dependent for p in s.portals):
                    for p in s.portals:
                        if p.dependent:
                            for d in s.outstanding_doors:
                                self.dependent_portals[d] = (s, p.dependent)
                else:
                    self.init_portals.append(s)
            for d in s.outstanding_doors:
                self.door_sector_map[d] = s
                # the descriptor's portal flag predates LocalSearch's per-seed portal choices and lobby links
                shape = s.descriptor.shape_construct[d]
                self.shape_map[d] = (d.portalAble and not (d.blocked or is_boss_trap(d)),) + shape[1:]
                if d.traversal_only:
                    self.constraints.append(Constraint(ConstraintType.Portal, [d], None))
                if d in s.descriptor.crystal_switch_doors:
                    self.switch_doors.append(d)
            if s.descriptor.must_enter_reqs:
                for req in s.descriptor.must_enter_reqs:
                    if isinstance(req, tuple) and all(d in s.outstanding_doors for d in req):
                        self.constraints.append(Constraint(ConstraintType.MustEnter, list(req), None))
                    elif req in s.outstanding_doors:
                        self.constraints.append(Constraint(ConstraintType.MustEnter, [req], None))
            # special constraint (we can formulate as must enter for now, the trick is for the ice cross - no traps allowed)
            if s.descriptor.special_reqs:
                participants = flatten(s.descriptor.special_reqs)
                self.constraints.append(Constraint(ConstraintType.Special, participants, None))
            if s.descriptor.crystal_reqs:
                for c_req in s.descriptor.crystal_reqs:
                    if c_req.type == 'any':
                        participants = flatten(c_req.must_have_color_access)
                        if c_req.must_enter_reqs:
                            participants += flatten(c_req.must_enter_reqs)
                        self.constraints.append(Constraint(ConstraintType.Crystal, participants, c_req))
                    else:
                        for req in c_req.must_have_color_access:
                            new_req = CrystalConstraint()
                            new_req.color = c_req.color
                            new_req.must_have_color_access.append(req)
                            self.constraints.append(Constraint(ConstraintType.Crystal, flatten(req), new_req))
            if s.descriptor.dead_end and s.outstanding_doors and all(not d.traversal_only for d in s.outstanding_doors):
                self.constraints.append(Constraint(ConstraintType.DeadEnd, s.outstanding_doors, None))
            if s.descriptor.is_neutral and not s.portals:
                self.constraints.append(Constraint(ConstraintType.Neutral, s.outstanding_doors, None))

        self.door_order = {d: i for i, d in enumerate(self.door_sector_map)}
        # without a source of Blue every door is reached in Orange, so the wiring carries no new color
        self.blue_possible = (any(c in SATURATED + (CrystalBarrier.Blue,) for s in sector_list
                                  for triples in s.descriptor.reachability.values() for x, c, req in triples)
                              or any(pit_barrier(d) in (CrystalBarrier.Blue, CrystalBarrier.Either)
                                     for d in self.door_sector_map if is_one_way(d)))

        for d, dep_info in self.dependent_portals.items():
            sector, enabling_portal = dep_info
            self.dependent_lookup.setdefault(enabling_portal.door, []).append(d)
        self.classify_drops(builder, sector_list, flags)
        self.big_key = BigKeyCheck.create(builder, sector_list, flags, self)
        escape_builder = flags.std_flag and builder.name == 'Hyrule Castle Dungeon'
        self.escape = EscapeCheck(sector_list, flags, self.big_key) if escape_builder else None
        self.blind = BlindCheck.create(sector_list, flags, self.big_key)
        self.path_checks = [c for c in (self.escape, self.blind) if c is not None]
        primary_portals = {id(p): p for s in sector_list for p in s.portals if portal_may_be_primary(p, sector_list)}
        # a portal the stitcher already linked has its lobby door, no longer outstanding
        primary_linked = any(p.door not in self.door_sector_map and primary_lobby(p.door, self) for p in primary_portals.values())
        self.primary_portal_required = bool(primary_portals) and not primary_linked
        self.primary_portal_doors = [p.door for p in primary_portals.values() if p.door in self.door_sector_map]

        self.door_constraint_map = defaultdict(list)
        for constraint in self.constraints:
            for d in constraint.doors:
                self.door_constraint_map[d].append(constraint)
        self.door_matches = defaultdict(list)
        for d in self.door_sector_map:
            self.door_matches[d] = []
            for potential_match in self.door_sector_map:
                if d == potential_match:
                    continue
                if not (can_connect(d, potential_match) or can_connect(potential_match, d)):
                    continue
                if (self.door_sector_map[d] == self.door_sector_map[potential_match]
                   and (self.door_sector_map[d].descriptor.is_neutral or len(self.door_sector_map[d].outstanding_doors) == 2)):
                    continue
                d_is_dead_end = d in self.door_constraint_map and any(c.type == ConstraintType.DeadEnd for c in self.door_constraint_map[d])
                d_is_must_enter = d in self.door_constraint_map and any(c.type == ConstraintType.MustEnter and d in c.doors and len(c.doors) == 1 for c in self.door_constraint_map[d])
                d_is_special = 'Ice Cross' in d.name and d in self.door_constraint_map and any(c.type == ConstraintType.Special for c in self.door_constraint_map[d])
                potential_is_dead_end = potential_match in self.door_constraint_map and any(c.type == ConstraintType.DeadEnd for c in self.door_constraint_map[potential_match])
                potential_is_must_enter = potential_match in self.door_constraint_map and any(c.type == ConstraintType.MustEnter and potential_match in c.doors and len(c.doors) == 1 for c in self.door_constraint_map[potential_match])
                potential_is_special = 'Ice Cross' in potential_match.name and potential_match in self.door_constraint_map and any(c.type == ConstraintType.Special for c in self.door_constraint_map[potential_match])

                if d.traversal_only:
                    if (potential_match.traversal_only or not valid_portal(potential_match, d, self)
                            or self.room_taken(potential_match)):
                        continue
                    if (self.door_sector_map[d].portals and all(p.destination for p in self.door_sector_map[d].portals)
                            and (potential_is_dead_end or potential_is_must_enter)):
                        continue

                if potential_match.traversal_only:
                    if d.traversal_only or not valid_portal(d, potential_match, self) or self.room_taken(d):
                        continue
                    if (self.door_sector_map[potential_match].portals and all(p.destination for p in self.door_sector_map[potential_match].portals)
                            and (d_is_dead_end or d_is_must_enter)):
                        continue

                # bad cases: dead end to dead end, must enter to must enter, dead end to must enter, must enter to dead end
                if ((d_is_dead_end and potential_is_dead_end)
                   or (d_is_must_enter and potential_is_must_enter)
                   or (d_is_dead_end and potential_is_must_enter)
                   or (d_is_must_enter and potential_is_dead_end)
                   or (d_is_special and potential_match.blocked)
                   or (d.blocked and potential_is_special)):
                    continue
                self.door_matches[d].append(potential_match)

    def classify_drops(self, builder, sector_list, flags):
        """Each hole's fall is a start (its overworld side is reachable), a dependent of the portals that lead out onto
        its overworld side, or neither. A shuffled fall that is neither is a free hook: matched to a Terminal but never
        a way in. A fall kept inside its sector matters only when some rooms are reached through it alone: as a
        dependent, one of its portals must be entered; as neither, those rooms are unreachable."""
        self.drop_starts, self.free_hooks, self.unreachable_landings = [], set(), []
        init_doors = {p.door for s in self.init_portals for p in s.portals}
        for s in sector_list:
            for region in sector_drop_portals(s):
                fall = next(ext.door for ext in region.exits if ext.door is not None)
                locked = fall not in s.outstanding_doors
                if locked and fall not in s.descriptor.locked_drop_landings:
                    continue
                way_in, enablers = self.drop_way_in(builder, region, sector_list, flags, init_doors)
                if way_in == 'start':
                    self.drop_starts.append(fall)
                elif way_in == 'dependent' and locked:
                    entries = [d for p in enablers for d in self.portal_entries(p, sector_list)]
                    self.constraints.append(Constraint(ConstraintType.MustEnter, entries, None))
                elif way_in == 'dependent':
                    for p in enablers:
                        self.dependent_lookup.setdefault(p.door, []).append(fall)
                elif locked:
                    self.unreachable_landings.append(fall)
                else:
                    self.free_hooks.add(fall)

    def room_taken(self, lobby):
        """Whether lobby's room already holds another portal lobby: a linked one, or a pinned one."""
        if lobby.roomIndex < 0:
            return False
        pinned = self.pinned_lobbies.get(lobby.roomIndex)
        return lobby.roomIndex in self.portal_rooms or (pinned is not None and pinned is not lobby)

    @staticmethod
    def drop_way_in(builder, region, sector_list, flags, init_doors):
        """('start' | 'dependent' | None, the portals leading out onto the hole's overworld side)."""
        world, player = region.world, region.player
        parent = drop_parent_region(region)
        if parent is None or (is_escape_builder(builder.name, flags.std_flag) and not landing_only_by_hole(region, sector_list)):
            return None, []
        if parent.name not in world.inaccessible_regions[player]:
            return 'start', []
        # a linked portal is held by its lobby's sector and by its emptied portal sector
        enablers = list({id(p): p for t in sector_list for p in t.portals if portal_overworld_side(p, world) == parent}.values())
        if any(p.door in init_doors for p in enablers):
            return 'start', []
        return ('dependent', enablers) if enablers else (None, [])

    def portal_entries(self, portal, sector_list):
        """The doors through which reaching a portal is entering: its own, or once linked, those of its lobby's sector
        (the emptied portal sector holds the portal too)."""
        if portal.door in self.door_sector_map:
            return [portal.door]
        return [d for t in sector_list if portal in t.portals for d in t.outstanding_doors]

    def free_hook_may_land(self, terminal):
        """A free hook adds nothing to what is reached, so every room its Terminal leads to must be reachable another
        way: through a two-way door (its other Terminals may be taken by free hooks too) or a portal."""
        if terminal.type != DoorType.Terminal:
            return False
        sector = self.door_sector_map[terminal]
        two_way = [d for d in sector.outstanding_doors if not is_one_way(d)]
        if not two_way:
            return False
        cache = sector.descriptor.state_cache
        landing = cache.get(terminal)
        if landing is None:
            return True
        reached = {r for d in two_way + [p.door for p in sector.portals] if d in cache for r in cache[d].visited_map}
        return all(r in reached or is_drop_portal(r) for r in landing.visited_map)


# a mirror scroll respawn resets the crystal state to Orange
ESCAPE_START_COLORS = (CrystalBarrier.Orange,)


BLUE, ORANGE = 1, 2


def walk_bits(arrive, color):
    """The colors a sector walk entered in color leaves a door in: Either after a switch, a barrier's color, or (Null,
    Both: no switch on the way) the color it was entered with."""
    if arrive == CrystalBarrier.Either:
        return BLUE | ORANGE
    return BLUE if arrive == CrystalBarrier.Blue else ORANGE if arrive == CrystalBarrier.Orange else color


def crossing_bits(door, bits):
    """The colors on the far side of door: none through a landing (a Terminal cannot be left through), a hole or warp
    falls only where its pit barrier allows, landing in the barrier's color; any other door keeps the color."""
    if door.type == DoorType.Terminal:
        return 0
    if door.type not in [DoorType.Hole, DoorType.Warp]:
        return bits
    barrier, fall = pit_barrier(door), 0
    for c in (BLUE, ORANGE):
        if bits & c and crystal_allows(barrier, CrystalBarrier.Blue if c == BLUE else CrystalBarrier.Orange):
            fall |= BLUE | ORANGE if barrier == CrystalBarrier.Either else crystal_bits(barrier) if barrier else c
    return fall


class NoBigKeyExplorationState(SimpleExplorationState):
    """Explores a sector without crossing big key doors."""

    def __init__(self, respect_traps, bk_door_names):
        super().__init__(respect_traps)
        self.bk_door_names = bk_door_names

    def append_door_to_list(self, door, door_list, collapse=True, cs_override=None):
        if door.bigKey or door.name in self.bk_door_names:
            return
        super().append_door_to_list(door, door_list, collapse, cs_override)


class BigKeyCheck:
    """Where big keys matter, the stitcher crosses no big key door until it has found a location that could hold the
    big key: the regions reached from the dungeon's entrances (in Orange) without crossing one, carrying the crystal
    color, must contain such a location."""

    @staticmethod
    def create(builder, sector_list, flags, c_info):
        from source.dungeon.DungeonStitcherV2 import check_for_special, get_special_big_key_doors
        world, player = flags.world, flags.player
        if world is None:  # flags not built from a world
            return None
        regions = [r for s in sector_list for r in s.regions]
        special = check_for_special(regions)
        if not ((flags.bk_doors_original and not builder.split_flag) or special):
            return None
        bk_names = set(get_special_big_key_doors(world, player))
        if not any(ext.door and (ext.door.bigKey or ext.door.name in bk_names) for r in regions for ext in r.exits):
            return None
        return BigKeyCheck(builder, sector_list, flags, special, bk_names, c_info)

    def __init__(self, builder, sector_list, flags, special, bk_names, c_info):
        self.world, self.player = flags.world, flags.player
        self.special, self.bk_names = special, bk_names
        self.v_trap_flag = flags.vanilla_traps
        self.sector_of = {r: s for s in sector_list for r in s.regions}
        self.portals = [p for s in sector_list for p in s.portals if not p.destination and p.dependent is None]
        # every hole's fall, locked or not, as Transitivity classifies it: a start, or opened by its enabling portals
        self.drop_starts, self.gated_drops = [], []
        init_doors = {p.door for s in c_info.init_portals for p in s.portals}
        for s in sector_list:
            for region in sector_drop_portals(s):
                fall = next(ext.door for ext in region.exits if ext.door is not None)
                way_in, enablers = c_info.drop_way_in(builder, region, sector_list, flags, init_doors)
                if way_in == 'start':
                    self.drop_starts.append(fall)
                elif way_in == 'dependent':
                    self.gated_drops.append((fall, enablers))
        self.cache = {}

    def explore(self, start_door, color=ORANGE):
        """Regions a walk entering through start_door in color (ORANGE or BLUE) reaches without a big key door, and
        the sector's outstanding doors it leaves through, each with the colors (bits) it arrives in beyond them."""
        key = start_door, color
        if key not in self.cache:
            state = NoBigKeyExplorationState(self.v_trap_flag, self.bk_names)
            state.crystal = CrystalBarrier.Blue if color == BLUE else CrystalBarrier.Orange
            state.extend_reachable_state(start_door)
            outstanding = self.sector_of[start_door.entrance.parent_region].outstanding_doors
            exits = {}
            for e in state.unattached_doors:
                if e.door in outstanding:
                    exits[e.door] = exits.get(e.door, 0) | crossing_bits(e.door, walk_bits(e.crystal, color))
            self.cache[key] = (set(state.visited_map), [(d, b) for d, b in exits.items() if b])
        return self.cache[key]

    def satisfied(self, connection_map, matches=None):
        """With matches (door -> possible partners), an unconnected door may lead into any unconnected partner: an
        over-approximation, so a False means no completion of this state can satisfy the check."""
        def partners(door):
            return self.partners(door, connection_map, matches)

        def lobbies(portal):
            doors = partners(portal.door) if portal.door.traversal_only else [portal.door]
            return [lb for lb in doors if not lb.traversal_only and lb.entrance.parent_region in self.sector_of]
        starts = [(lb, ORANGE) for p in self.portals for lb in lobbies(p)] + [(f, ORANGE) for f in self.drop_starts]
        regions, seen, queue = set(), set(starts), deque(starts)
        gated = list(self.gated_drops)
        while queue:
            door, color = queue.popleft()
            visited, reach = self.explore(door, color)
            regions |= visited
            for d, bits in reach:
                for partner in partners(d):
                    if partner.traversal_only or partner.entrance.parent_region not in self.sector_of:
                        continue
                    for c in (BLUE, ORANGE):
                        if bits & c and (partner, c) not in seen:
                            seen.add((partner, c))
                            queue.append((partner, c))
            if not queue:
                # a gated hole opens once a lobby leading out onto its overworld side is reached
                opened = [fall for fall, enablers in gated
                          if any(lb.entrance.parent_region in regions for p in enablers for lb in lobbies(p))]
                gated = [g for g in gated if g[0] not in opened]
                for fall in opened:
                    if (fall, ORANGE) not in seen:
                        seen.add((fall, ORANGE))
                        queue.append((fall, ORANGE))
        return self.holds_big_key(regions)

    def holds_big_key(self, regions):
        """Whether the regions hold a location that could hold the big key."""
        from source.dungeon.DungeonStitcherV2 import count_locations_exclude_big_chest
        locations = [loc for r in regions for loc in r.locations]
        if self.special:
            return any(loc.forced_big_key() for loc in locations)
        return count_locations_exclude_big_chest(locations, self.world, self.player) > 0

    @staticmethod
    def partners(door, connection_map, matches):
        if door in connection_map:
            return [connection_map[door]]
        if matches is not None:
            return [m for m in matches.get(door, []) if m not in connection_map]
        return []

    def walk(self, start_door, connection_map, matches=None):
        """The regions reached from start_door (in Orange) without crossing a big key door."""
        regions, seen, queue = set(), {(start_door, ORANGE)}, deque([(start_door, ORANGE)])
        while queue:
            door, color = queue.popleft()
            visited, reach = self.explore(door, color)
            regions |= visited
            for d, bits in reach:
                for partner in self.partners(d, connection_map, matches):
                    if partner.traversal_only or partner.entrance.parent_region not in self.sector_of:
                        continue
                    for c in (BLUE, ORANGE):
                        if bits & c and (partner, c) not in seen:
                            seen.add((partner, c))
                            queue.append((partner, c))
        return regions


class PathCheck:
    """Paths the stitcher requires from a room inside the dungeon. Walks only cross connections a witness has made,
    entering each sector through its directional reachability. Subclasses give the requirements, (root, targets)
    pairs: some region in targets must be reached walking from root."""

    def __init__(self, sector_list, flags, roots, big_key=None):
        self.sector_of = {r: s for s in sector_list for r in s.regions}
        self.v_trap_flag = flags.vanilla_traps
        self.start_states = {r: self.explore_from(r) for r in roots}
        # where big keys matter, the stitcher's walk crosses no big key door until it finds a possible big key location
        self.big_key = big_key
        self.start_doors = {r: next(ext.door for ext in r.exits if ext.door is not None) for r in roots}

    def requirements(self, connection_map, matches):
        """The (root, targets) pairs, or None when they can't be met yet."""
        raise NotImplementedError

    def explore_from(self, region):
        start_door = next(ext.door for ext in region.exits if ext.door is not None)
        state = SimpleExplorationState(self.v_trap_flag)
        state.extend_reachable_state(start_door)
        outstanding = self.sector_of[region].outstanding_doors
        reach = [(e.door, e.crystal, e.flag) for e in state.unattached_doors if e.door in outstanding]
        return state.visited_map, reach

    def satisfied(self, connection_map, matches=None):
        """With matches (door -> possible partners), a door not yet connected may lead into any unconnected partner:
        an over-approximation, so a False means no completion of this state can satisfy the paths."""
        reqs = self.requirements(connection_map, matches)
        if reqs is None:
            return False
        reqs = [(root, targets) for root, targets in reqs if targets]
        if self.big_key is not None:
            reqs = self.past_big_key_doors(reqs, connection_map, matches)
            if reqs is None:
                return False
        roots = {root for root, targets in reqs}
        for color in ESCAPE_START_COLORS:
            walks = {root: self.walk(root, color, connection_map, matches) for root in roots}
            if not all(self.found(walks[root], targets) for root, targets in reqs):
                return False
        return True

    def past_big_key_doors(self, reqs, connection_map, matches):
        """The requirements a walk without big key doors leaves to the full walk, or None if one can't be met: a target
        it misses is out of reach unless it found a possible big key location (colors relaxed)."""
        left = []
        for root, targets in reqs:
            regions = self.big_key.walk(self.start_doors[root], connection_map, matches)
            if regions & targets:
                continue
            if not self.big_key.holds_big_key(regions):
                return None
            left.append((root, targets))
        return left

    def walk(self, start, color, connection_map, matches=None):
        """The (region map, color) of every entry made walking from a root region."""
        visited_map, reach = self.start_states[start]
        entries = [(visited_map, color)]
        queue, seen = deque([(reach, color)]), set()
        while queue:
            reach, color = queue.popleft()
            for door, new_color, required in reach:
                if not crystal_allows(required, color):
                    continue
                if door in connection_map:
                    partners = [connection_map[door]]
                elif matches is not None:
                    partners = [m for m in matches[door] if m not in connection_map]
                else:
                    continue
                color_after = new_color if new_color not in [CrystalBarrier.Null, CrystalBarrier.Both] else color
                for entered in partners:
                    descriptor = self.sector_of[entered.entrance.parent_region].descriptor
                    state = descriptor.state_cache.get(entered)
                    if entered.traversal_only or state is None:
                        continue  # leaving the dungeon, or a door that can't be entered (e.g. a pit source)
                    if (entered, color_after) in seen:
                        continue
                    seen.add((entered, color_after))
                    entries.append((state.visited_map, color_after))
                    queue.append((descriptor.reachability[entered], color_after))
        return entries

    @staticmethod
    def found(entries, targets):
        for visited_map, color in entries:
            for region in targets:
                if region in visited_map:
                    visited_color = visited_map[region][0]
                    if visited_color in [CrystalBarrier.Null, CrystalBarrier.Both, CrystalBarrier.Either, color]:
                        return True
        return False


class EscapeCheck(PathCheck):
    """Standard escape in the Hyrule Castle Dungeon builder: the mirror scroll returns Link to Cellblock or Throne Room,
    so both must lead back to the south lobby (Throne Room may go through Cellblock) and Cellblock must reach Throne
    Room."""

    def __init__(self, sector_list, flags, big_key=None):
        regions = {r.name: r for s in sector_list for r in s.regions}
        self.cellblock = regions['Hyrule Dungeon Cellblock']
        self.throne_room = regions['Hyrule Castle Throne Room']
        self.portal = next(p for s in sector_list for p in s.portals if p.name == 'Hyrule Castle South')
        super().__init__(sector_list, flags, [self.cellblock, self.throne_room], big_key)

    def lobby(self, connection_map):
        door = self.portal.door
        if door.traversal_only:
            return connection_map[door].entrance.parent_region if door in connection_map else None
        return door.entrance.parent_region

    def requirements(self, connection_map, matches):
        lobby = self.lobby(connection_map)
        if lobby is None and matches is None:
            return None
        lobby_targets = {lobby} if lobby else set()  # an unknown lobby can't be checked yet
        return [(self.cellblock, lobby_targets), (self.cellblock, {self.throne_room}),
                (self.throne_room, lobby_targets | {self.cellblock})]


class BlindCheck(PathCheck):
    """With Blind as Thieves Town's boss, the stitcher requires a path from Blind's Cell to the boss room."""

    @staticmethod
    def create(sector_list, flags, big_key):
        world = flags.world
        if world is None:
            return None
        boss = world.get_dungeon('Thieves Town', flags.player).boss
        if boss is None or boss.enemizer_name != 'Blind':
            return None
        regions = {r.name: r for s in sector_list for r in s.regions}
        cell, boss = regions.get("Thieves Blind's Cell"), regions.get('Thieves Boss')
        return BlindCheck(sector_list, flags, cell, boss, big_key) if cell and boss else None

    def __init__(self, sector_list, flags, cell, boss, big_key):
        self.cell, self.boss = cell, boss
        super().__init__(sector_list, flags, [cell], big_key)

    def requirements(self, connection_map, matches):
        return [(self.cell, {self.boss})]


def _door_type_index(self):
    """Doors by hanger type and by hook type, built once per ConstraintInfo."""
    if getattr(self, '_type_index', None) is None:
        by_hanger, by_hook = defaultdict(list), defaultdict(list)
        for d in self.door_sector_map:
            if hanger_from_door(d) is not None:
                by_hanger[hanger_key(d)].append(d)
            if hook_from_door(d) is not None:
                by_hook[hook_key(d)].append(d)
        self._type_index = (by_hanger, by_hook)
    return self._type_index


ConstraintInfo.door_type_index = _door_type_index


def valid_portal(door, match_door, c_info):
    """Whether door may be the lobby of match_door's portal: the stitcher's candidate filter for that portal's role, the
    same however late in the search the portal is connected. Whether it may be the primary portal's lobby is
    primary_lobby."""
    builder = c_info.builder
    hc_flag = c_info.flags.std_flag and 'Hyrule Castle' in builder.name
    rupee_bow_flag = hc_flag and c_info.flags.rupee_bow_flag
    destination = all(p.destination for p in c_info.door_sector_map[match_door].portals)
    return (door.portalAble
            and not is_blind_escort_door(door, c_info.flags.world, c_info.flags.player)
            and (not c_info.flags.vanilla_traps or not door.blocked or is_boss_trap(door))
            # a destination portal is left through to reach its overworld side (the stitcher's destination filter)
            and (not destination or (door.passage and (not c_info.flags.std_flag or not door.standard_restricted)
                                     and (not rupee_bow_flag or not door.rupee_bow_restricted)))
            and (destination or ((not hc_flag or not door.standard_restricted)
                                 and (not rupee_bow_flag or not door.rupee_bow_restricted))))


def primary_lobby(door, c_info):
    """The stitcher gives the primary portal a door that is no dead end and, unless the big key may be anywhere, needs
    no big key to leave (bk_shuffle_req); other portals may take either."""
    return not door.deadEnd and (not door.bk_shuffle_req or c_info.flags.bk_shuffle_flag or c_info.builder.split_flag)


def violates_restriction(a, b, c_info):
    """An initial connection pins both of its doors to each other."""
    return c_info.restricted_doors.get(a, b) is not b or c_info.restricted_doors.get(b, a) is not a


def primary_portal_possible(connection_map, c_info, complete=False):
    """The stitcher picks its primary portal from the portals that may be primary and gives it a primary_lobby door.
    Until complete, an unconnected portal can still take such a door."""
    if not c_info.primary_portal_required:
        return True
    return any((p not in connection_map and not complete) or (p in connection_map and primary_lobby(connection_map[p], c_info))
               for p in c_info.primary_portal_doors)


def portal_may_be_primary(portal, sector_list):
    """The stitcher picks the primary portal at random from these and never gives it a dead-end door."""
    if portal.destination:
        return False
    if portal.dependent is None:
        return True
    # a dependent portal is chosen only when it is the builder's sole non-destination portal
    return not any(not p.destination and p is not portal for s in sector_list for p in s.portals)


class ConstraintType(Enum):
    MustEnter = 1
    Special = 2  # used for ice cross for now?
    Crystal = 3
    DeadEnd = 4
    Neutral = 5
    Portal = 6
    Any = 7


class Constraint:

    def __init__(self, type, doors, constraint):
        self.type = type
        self.doors = list(doors)
        self.constraint = constraint


class Transitivity:
    def __init__(self, door_list, constraint_list, initial_connections):
        self.remaining_doors = list(door_list)
        self.unconnected_doors = {}  # door -> potential crystal state
        self.door_path = []  # door choices made to get to this point
        self.connection_map = {}  # hard connections made
        self.crystal_switch_included = False
        self.door_states = {}  # crystal state each connected door was crossed in
        self.wiring_settled = False  # the escape and big key checks are met by the connections made

        # which constraints are satisfied and remaining?
        self.unsatisfied_constraints = list(constraint_list)
        self.satisfied_constraints = []
        self.initial_connections = list(initial_connections)

    def copy(self):
        copy = Transitivity(self.remaining_doors, self.unsatisfied_constraints, self.initial_connections)
        copy.unconnected_doors.update(self.unconnected_doors)
        copy.door_path.extend(self.door_path)
        copy.connection_map.update(self.connection_map)
        copy.crystal_switch_included = self.crystal_switch_included
        copy.door_states.update(self.door_states)
        copy.wiring_settled = self.wiring_settled
        copy.satisfied_constraints.extend(self.satisfied_constraints)
        return copy

    def append_sector_free(self, sector, c_info):
        skip_doors = set()
        for p in sector.portals:
            if not p.destination and p.door in sector.descriptor.reachability:
                for triple in sector.descriptor.reachability.get(p.door, []):
                    d, c, f = triple
                    if d in skip_doors:
                        continue
                    self.remaining_doors.remove(d)
                    self.unconnected_doors[d] = CrystalBarrier.Orange if c == CrystalBarrier.Null else c
                    self.door_path.append(d)
                    if d in c_info.switch_doors:
                        self.crystal_switch_included = True
                    skip_doors.add(d)
        if 'Sewer Access Portal' in sector.sector_key():
            for d in sector.outstanding_doors:
                self.remaining_doors.remove(d)
                self.unconnected_doors[d] = CrystalBarrier.Orange
                self.door_path.append(d)
                if d in c_info.switch_doors:
                    self.crystal_switch_included = True
        for p in sector.portals:  # entered from the overworld, as connect_door enables the portals of a sector entered
            for enabled_door in c_info.dependent_lookup.get(p.door, []):
                if enabled_door in self.remaining_doors:
                    self.unconnected_doors[enabled_door] = CrystalBarrier.Orange
                    self.remaining_doors.remove(enabled_door)

    # big task here - a lot of doors are "equivalent" logically for what we're checking
    # and so shouldn't be explored independently, not sure how to determine that here
    def find_connectable_doors(self, c_info):
        connectable_doors = []
        # in a fixed order, so states with the same doors offer the same representatives
        unconnected = sorted(self.unconnected_doors, key=c_info.door_order.__getitem__)
        doors_to_check = unconnected + self.remaining_doors
        doors_to_check_set = set(doors_to_check)
        unconnected_set = set(self.unconnected_doors.keys())
        # check for forced doors first
        for d, possibles in c_info.door_matches.items():
            if d not in unconnected_set:
                continue
            if any(d in f for f in self.initial_connections):
                connection = next(f for f in self.initial_connections if d in f)
                if d != connection[1]:
                    connection = connection[1], connection[0]
                connectable_doors.append(connection)
                break
            forced_connection = self.is_door_forced(possibles, doors_to_check_set)
            if forced_connection and d in c_info.free_hooks and not c_info.free_hook_may_land(forced_connection):
                continue
            if forced_connection and (d.traversal_only or forced_connection.traversal_only) and \
                    self.portal_room_taken(d if forced_connection.traversal_only else forced_connection, c_info):
                continue
            if forced_connection and self.can_fall(d) and not violates_restriction(forced_connection, d, c_info):
                connectable_doors.append((forced_connection, d))
                break  # short-circuit, we'll just use this one anyway
        # for door, info in c_info.dependent_portals.items():
        #     dependent, enabler = info
        #     if all(d in self.remaining_doors for d in dependent.outstanding_doors) and enabler.door not in self.remaining_doors:
        #         connectable_doors.append((door, None))

        if connectable_doors:
            return connectable_doors[:1]

        doors_to_check = self.winnow_doors_to_check(doors_to_check, c_info)
        doors_to_connect = self.get_unique_unconnected_doors(c_info, unconnected)
        for d in doors_to_check:
            hanger_type = hanger_from_door(d)
            if hanger_type is None:
                continue  # a pit source cannot be entered
            for available in doors_to_connect:
                if available == d:  # might allow self-connecting spirals someday here, not too important for logic though
                    continue
                if available in c_info.free_hooks:
                    if c_info.free_hook_may_land(d) and not violates_restriction(d, available, c_info):
                        connectable_doors.append((d, available))
                    continue
                if d in c_info.restricted_doors and c_info.restricted_doors[d] != available:
                    continue
                if available in c_info.restricted_doors and c_info.restricted_doors[available] != d:
                    continue
                if available.traversal_only:
                    if (valid_portal(d, available, c_info) and not self.portal_room_taken(d, c_info)
                       and (available not in c_info.dependent_portals or available in self.unconnected_doors)):
                        connectable_doors.append((d, available))
                elif d.traversal_only:
                    if (valid_portal(available, d, c_info) and not self.portal_room_taken(available, c_info)
                       and (d not in c_info.dependent_portals or d in self.unconnected_doors)):
                        connectable_doors.append((d, available))
                elif 'Ice Cross' in d.name:
                    if hook_from_door(available) == hanger_type and not available.blocked:
                        connectable_doors.append((d, available))
                elif 'Ice Cross' in available.name:
                    if hook_from_door(available) == hanger_type and not d.blocked:
                        connectable_doors.append((d, available))
                else:
                    if hook_from_door(available) == hanger_type and self.can_fall(available):
                        connectable_doors.append((d, available))
        connectable_doors.sort(key=lambda c: self.score_possible_connection(c, c_info))
        return connectable_doors


    def balance_term(self, sector, remaining_set, c_info):
        """An unentered sector's net open doors in the branches-vs-dead-ends balance: what entering it opens, less the
        door it is entered through and doors it can no longer use."""
        doors = [d for d in sector.outstanding_doors if d in remaining_set]
        entries = [d for d in doors if hanger_from_door(d) is not None]  # a pit source is never an entry
        if (sector.portals and any(not p.destination for p in sector.portals)) or not entries:
            # entered from the overworld (a portal, or only its hole): it costs no open door and opens every door left
            return len(doors)
        best = max(sum(1 for item in sector.descriptor.reachability.get(d, []) if item[0] in remaining_set)
                   for d in entries)
        missing_doors = len(doors) - best
        forced_doors = 0
        for d in sector.outstanding_doors:
            if d in self.unconnected_doors or d in self.connection_map:
                continue  # can't be forced if already reached or connected
            if is_one_way(d):
                continue  # a pit landing within its own sector is how a missing terminal is entered, not waste
            # wasted if every partner is taken, or forms a closed pair with it inside the sector
            if all(m in self.connection_map or self.closed_pair(d, m, sector) for m in c_info.door_matches[d]):
                forced_doors += 1
        return best - 2 - missing_doors - forced_doors

    def portal_room_taken(self, lobby, c_info):
        """Whether lobby's room already holds a portal lobby."""
        if lobby.roomIndex < 0:
            return False
        return c_info.room_taken(lobby) or any(
            a.traversal_only and b.roomIndex == lobby.roomIndex for a, b in self.connection_map.items())

    def can_fall(self, door):
        """A pit source's own crystal barrier must be crossable from the state it was reached in."""
        if not is_one_way(door) or door not in self.unconnected_doors:
            return True
        return crystal_allows(pit_barrier(door), self.unconnected_doors[door])

    @staticmethod
    def is_door_forced(possibles, doors_to_check_set):
        found_forced, forced_connection = False, None
        for p in possibles:
            if p in doors_to_check_set:
                if found_forced:
                    return None # found multiple possible doors
                else:
                    forced_connection = p
                    found_forced = True
        return forced_connection

    def winnow_doors_to_check(self, doors_to_check, c_info):
        reachability_dict = {}
        portals_left = any(d.traversal_only for d in doors_to_check)
        for door in doors_to_check:
            if hanger_from_door(door) is None:
                continue  # a pit source is never attached as a hanger
            constraint_flag = any(door in c.doors for c in self.unsatisfied_constraints)
            reach_key = (hanger_key(door), constraint_flag) + c_info.shape_map[door]
            if door.type == DoorType.Terminal:
                # the static shape ignores which pit sources are still unused behind a landing, so equally shaped
                # terminals are not interchangeable; offer each one
                reach_key += (door.name,)
            if door in c_info.restricted_doors:
                reach_key += (door.name,)  # a pinned door takes only its partner, so it stands for no other door
            reach_key += self.reached_partner_limits(door, c_info, portals_left)
            reachability_dict[reach_key] = door  # If reachability is the same, the door will be overwritten
        return list(reachability_dict.values())  # Get the doors from the dictionary

    @staticmethod
    def reached_partner_limits(door, c_info, portals_left):
        """What the shape leaves out about the doors entering through door opens: a pinned door takes only its partner,
        and while portals are left a lobby may take one, limited by its room."""
        limits = []
        for reached, _, _ in c_info.door_sector_map[door].descriptor.reachability.get(door, []):
            if reached == door:
                continue
            if reached in c_info.restricted_doors:
                limits.append(('pin', reached.name))
            elif portals_left and reached.portalAble and not reached.blocked:
                limits.append(('lobby', reached.roomIndex))
        return tuple(sorted(limits))

    def get_unique_unconnected_doors(self, c_info, unconnected):
        unique_dict = {}
        for door in unconnected:
            reachability = c_info.door_sector_map[door].descriptor.reachability
            if door in reachability:
                reach_key = tuple(sorted({d.name: (c, f) for d, c, f in reachability[door]}.items()))  # Convert dict to tuple for hashing
            else:
                reach_key = ()
            # a pit source's own barrier decides the landing color, so it distinguishes otherwise equal sources
            barrier = door.crystal if is_one_way(door) else None
            pin = door.name if door in c_info.restricted_doors else None
            unique_dict[(hook_from_door(door), self.unconnected_doors[door], barrier, pin) + reach_key] = door
        return list(unique_dict.values())

    def score_possible_connection(self, connection, c_info):
        if connection[0] in c_info.switch_doors and not self.crystal_switch_included:
            return 5
        best = 0
        for constraint in self.unsatisfied_constraints:
            if connection[0] in constraint.doors:
                new_score = self.score_against_constraint(connection, constraint)
                if new_score > best:
                    best = new_score
        return best

    def score_against_constraint(self, connection, constraint):
        if constraint.type == ConstraintType.MustEnter:
            return 4
        if constraint.type == ConstraintType.Special:
            return 3
        if constraint.type == ConstraintType.Crystal:
            if constraint.constraint.contains_color_access(connection[0]):
                crystal = self.unconnected_doors[connection[1]]
                color = constraint.constraint.color
                if crystal in [CrystalBarrier.Either, CrystalBarrier.Both] or (color == 'blue' and crystal == CrystalBarrier.Blue) or (color == 'orange' and crystal == CrystalBarrier.Orange):
                    return 2
                return 0  # if it's not fulfilling a requirement, it's not a high priority
            if constraint.constraint.contains_color_access(connection[1]) and connection[0] in self.unconnected_doors:
                crystal = self.unconnected_doors[connection[0]]
                color = constraint.constraint.color
                if crystal in [CrystalBarrier.Either, CrystalBarrier.Both] or (color == 'blue' and crystal == CrystalBarrier.Blue) or (color == 'orange' and crystal == CrystalBarrier.Orange):
                    return 2
                return 0
            return 2
        if constraint.type in [ConstraintType.DeadEnd, ConstraintType.Portal]:
            return 1
        return 0

    def is_complete(self, c_info):
        if self.unsatisfied_constraints or self.remaining_doors:
            return False
        if not primary_portal_possible(self.connection_map, c_info, complete=True):
            return False
        if not all(c.satisfied(self.connection_map) for c in c_info.path_checks):
            return False
        return c_info.big_key is None or c_info.big_key.satisfied(self.connection_map)

    def priority(self):
        # return 0
        # doors_left = len(self.remaining_doors) + len(self.unconnected_doors)
        # number of constraints satisfied per depth
        # extraneous_depth = len(self.door_path) - len(self.satisfied_constraints)
        # efficiency_ratio = len(self.satisfied_constraints) / len(self.door_path)
        # efficiency_score = (-extraneous_depth * 100) + len(self.door_path)  # depth bonus

        unsatisfied_crystal = False
        constraints_score = 0
        for constraint in self.unsatisfied_constraints:
            if constraint.type == ConstraintType.MustEnter:
                constraints_score += 4
            elif constraint.type == ConstraintType.Special:
                constraints_score += 3
            elif constraint.type == ConstraintType.Crystal:
                unsatisfied_crystal = True
                constraints_score += 2
            elif constraint.type in [ConstraintType.DeadEnd, ConstraintType.Portal]:
                constraints_score += 1
            else:
                constraints_score += 0.5
        if unsatisfied_crystal and not self.crystal_switch_included:
            constraints_score += 5
        if constraints_score == 0:
            constraints_score = .00001
        score = len(self.door_path) / constraints_score  # penalize for unsatisfied constraints
        return -score  # for min-heap, need to negate priority

    def connect_door(self, connection, c_info):
        t = self.copy()
        hanger, hook = connection  # we are attaching the hanger to the hook
        t.door_path.append(hanger)
        t.connection_map[hook] = hanger
        t.connection_map[hanger] = hook
        if hanger in c_info.switch_doors:
            t.crystal_switch_included = True
        if hook in c_info.free_hooks:  # matched to the Terminal, but reaches nothing through it
            t.unconnected_doors.pop(hook)
            if hanger in t.remaining_doors:
                t.remaining_doors.remove(hanger)
            t.unconnected_doors.pop(hanger, None)
            t.satisfy_constraints(hanger, hook, CrystalBarrier.Null, CrystalBarrier.Null)
            return t

        # deal with reachabale remaining doors/unnconnected doors
        crystal_prop = t.unconnected_doors.pop(hook)  # the hook is always on the reached side
        hook_cs = crystal_prop
        one_way = is_one_way(hook)
        if one_way and pit_barrier(hook):
            crystal_prop = pit_barrier(hook)  # falling through a barrier-gated pit leaves in the pit's color
        backprop_queue = deque([])
        visited = set()
        if hanger in t.remaining_doors:
            t.remaining_doors.remove(hanger)
        if hanger in t.unconnected_doors:
            hanger_cs = t.unconnected_doors.pop(hanger)
            if not hanger.blocked:
                if crystal_prop == CrystalBarrier.Null and hanger_cs != CrystalBarrier.Null:
                    crystal_prop = hanger_cs
                if ((hanger_cs == CrystalBarrier.Blue and crystal_prop == CrystalBarrier.Orange) or
                   (hanger_cs == CrystalBarrier.Orange and crystal_prop == CrystalBarrier.Blue)):
                    crystal_prop = CrystalBarrier.Both
                if hanger_cs in [CrystalBarrier.Either, CrystalBarrier.Both]:
                    crystal_prop = hanger_cs

        # back-propagate crystal state - through queue
        if not hanger.blocked and crystal_prop not in [CrystalBarrier.Either, CrystalBarrier.Both]:
            hook_reach = c_info.door_sector_map[hook].descriptor.reachability
            if hook in hook_reach and hook_reach[hook]:
                self_hook = next((pair for pair in hook_reach[hook] if pair[0] == hook), None)
                if self_hook and self_hook[1] == CrystalBarrier.Either:
                    crystal_prop = self_hook[1]
        reachability = c_info.door_sector_map[hanger].descriptor.reachability
        for triple in reachability.get(hanger, []):
            reachable, new_crystal, crystal_req = triple
            if crystal_req == CrystalBarrier.Blue and crystal_prop in [CrystalBarrier.Orange, CrystalBarrier.Null]:
                continue  # can't cross here
            if crystal_req == CrystalBarrier.Orange and crystal_prop == CrystalBarrier.Blue:
                continue  # can't cross here
            new_crystal = new_crystal if new_crystal not in [CrystalBarrier.Null, CrystalBarrier.Both] else crystal_prop
            # todo: decoupled doors? algorithm could be made more flexibile in that case? not sure it matters much
            if reachable != hanger and reachable in t.remaining_doors:  # second condition mean it hasn't been seen yet
                t.unconnected_doors[reachable] = new_crystal
                t.remaining_doors.remove(reachable)
            if reachable == hanger and new_crystal != CrystalBarrier.Null and not one_way:  # no climbing back up a pit
                backprop_queue.append((hook, new_crystal))
                visited.add((hook, new_crystal))

        # special handling for ice cross and similar cases (walks the hook side from the hanger side: two-way only)
        if not hanger.blocked and not one_way:
            reachability = c_info.door_sector_map[hook].descriptor.reachability
            for triple in reachability.get(hook, []):
                reachable, new_crystal, crystal_req = triple
                if crystal_req == CrystalBarrier.Blue and crystal_prop in [CrystalBarrier.Orange, CrystalBarrier.Null]:
                    continue  # can't cross here
                if crystal_req == CrystalBarrier.Orange and crystal_prop == CrystalBarrier.Blue:
                    continue  # can't cross here
                if reachable != hook and reachable in t.remaining_doors:
                    new_crystal = new_crystal if new_crystal not in [CrystalBarrier.Null, CrystalBarrier.Both] else crystal_prop
                    t.unconnected_doors[reachable] = new_crystal
                    t.remaining_doors.remove(reachable)

        while backprop_queue:
            backprop_door, new_crystal = backprop_queue.pop()
            reachability = c_info.door_sector_map[backprop_door].descriptor.reachability
            for triple in reachability.get(backprop_door, []):
                reachable, c_prop, c_req = triple
                if reachable != backprop_door:
                    if reachable in t.unconnected_doors:
                        # a barrier on the way (c_prop) fixes the color on arrival; only an unforced path carries Either
                        arrival = new_crystal if c_prop in [CrystalBarrier.Null, CrystalBarrier.Both] else c_prop
                        if t.unconnected_doors[reachable] not in [CrystalBarrier.Either, CrystalBarrier.Both] and arrival in [CrystalBarrier.Either, CrystalBarrier.Both]:
                            t.unconnected_doors[reachable] = arrival
                    if reachable in t.connection_map:
                        if c_prop == CrystalBarrier.Null and reachable.type != DoorType.Terminal:  # never back up a pit
                            target = t.connection_map[reachable]
                            target_crystal = pit_barrier(reachable) if is_one_way(reachable) and pit_barrier(reachable) else new_crystal
                            if (target, target_crystal) not in visited:
                                visited.add((target, target_crystal))
                                backprop_queue.append((target, target_crystal))

        # the new pair's colors are stored first, so they spread through the connection like any other
        t.door_states[hook] = hook_cs
        t.door_states[hanger] = crystal_prop
        changed = {hanger, hook} | {d for d, st in t.unconnected_doors.items() if self.unconnected_doors.get(d) != st}
        t.propagate_colors(c_info, changed)

        # deal with enabled portals
        for p in c_info.door_sector_map[hanger].portals:
            for enabled_door in c_info.dependent_lookup.get(p.door, []):
                if enabled_door in t.remaining_doors:
                    t.unconnected_doors[enabled_door] = CrystalBarrier.Orange
                    t.remaining_doors.remove(enabled_door)

        # deal with newly satisfied constraints
        t.satisfy_constraints(hanger, hook, crystal_prop, hook_cs)
        t.satisfy_color_access()

        return t

    def satisfy_color_access(self):
        """A crystal constraint is met once one of its color-access doors holds the needed color, whenever it arrives."""
        kept = []
        for constraint in self.unsatisfied_constraints:
            if constraint.type == ConstraintType.Crystal:
                needed = CrystalBarrier.Blue if constraint.constraint.color == 'blue' else CrystalBarrier.Orange
                if any(constraint.constraint.contains_color_access(d)
                       and self.door_states.get(d, self.unconnected_doors.get(d)) in (needed, CrystalBarrier.Either, CrystalBarrier.Both)
                       for d in constraint.doors):
                    self.satisfied_constraints.append(constraint)
                    continue
            kept.append(constraint)
        self.unsatisfied_constraints = kept

    def satisfy_constraints(self, hanger, hook, crystal_prop, hook_cs):
        """Moves the constraints this connection meets from unsatisfied to satisfied."""
        new_unsatisfied_constraints = []
        for constraint in self.unsatisfied_constraints:
            if ConstraintType.Portal == constraint.type and (hook in constraint.doors or hanger in constraint.doors):
                self.satisfied_constraints.append(constraint)
            elif hanger in constraint.doors:
                if constraint.type in [ConstraintType.MustEnter, ConstraintType.Special, ConstraintType.DeadEnd]:
                    self.satisfied_constraints.append(constraint)
                elif constraint.type == ConstraintType.Crystal:
                    needed_color = CrystalBarrier.Blue if constraint.constraint.color == 'blue' else CrystalBarrier.Orange
                    if (not constraint.constraint.contains_color_access(hanger)
                            or crystal_prop in [needed_color, CrystalBarrier.Either, CrystalBarrier.Both]):
                        self.satisfied_constraints.append(constraint)
                    else:
                        new_unsatisfied_constraints.append(constraint)
                else:
                    new_unsatisfied_constraints.append(constraint)
            # fulfill color required by back propagation
            elif hook in constraint.doors:
                if constraint.type == ConstraintType.Crystal:
                    needed_color = CrystalBarrier.Blue if constraint.constraint.color == 'blue' else CrystalBarrier.Orange
                    if (constraint.constraint.contains_color_access(hook)
                            and hook_cs in [needed_color, CrystalBarrier.Either, CrystalBarrier.Both]):
                        self.satisfied_constraints.append(constraint)
                    else:
                        new_unsatisfied_constraints.append(constraint)
            else:
                new_unsatisfied_constraints.append(constraint)
        self.unsatisfied_constraints = new_unsatisfied_constraints

    def propagate_colors(self, c_info, changed):
        """Carries every crystal color a door is reached in through the sector walks and the connections already made,
        so a color that arrives later still reaches the doors behind it (back-propagation alone only spreads Either).
        The previous state was already propagated, so the walk starts from the doors this connection changed."""
        blue, orange = 1, 2
        bits = {d: crystal_bits(s) for d, s in self.door_states.items()}
        for d, s in self.unconnected_doors.items():
            bits[d] = bits.get(d, 0) | crystal_bits(s)
        queue = deque((d, bits[d]) for d in changed if d in bits)
        grown = set()

        def add(door, new_bits):
            old = bits.get(door, 0)
            if new_bits and old | new_bits != old:
                bits[door] = old | new_bits
                grown.add(door)
                queue.append((door, new_bits))

        while queue:
            door, door_bits = queue.popleft()
            sector = c_info.door_sector_map.get(door)
            if sector is None:
                continue
            for x, arrive, req in sector.descriptor.reachability.get(door, []):
                for c in (blue, orange):
                    if not door_bits & c or (req == CrystalBarrier.Blue and c == orange) or (req == CrystalBarrier.Orange and c == blue):
                        continue
                    # Both: reached in either color with no switch, so the color carries through
                    add(x, 3 if arrive == CrystalBarrier.Either
                        else blue if arrive == CrystalBarrier.Blue else orange if arrive == CrystalBarrier.Orange else c)
            partner = self.connection_map.get(door)
            if partner is None or door.type == DoorType.Terminal:
                continue  # unconnected, or a landing (cannot be left through)
            if door.type in [DoorType.Hole, DoorType.Warp]:
                barrier = pit_barrier(door)
                fall = 0
                for c in (blue, orange):
                    if door_bits & c and crystal_allows(barrier, CrystalBarrier.Blue if c == blue else CrystalBarrier.Orange):
                        fall |= 3 if barrier == CrystalBarrier.Either else crystal_bits(barrier) if barrier else c
                add(partner, fall)
            else:
                add(partner, door_bits)
        for d in grown:
            state = CrystalBarrier.Both if bits[d] == 3 else CrystalBarrier.Blue if bits[d] == blue else CrystalBarrier.Orange
            if d in self.remaining_doors and d.type != DoorType.Terminal:
                self.remaining_doors.remove(d)  # newly walkable in a color that arrived later
                self.unconnected_doors[d] = state
            elif d in self.unconnected_doors:
                if self.unconnected_doors[d] not in [CrystalBarrier.Either, CrystalBarrier.Both]:
                    self.unconnected_doors[d] = state
            elif d in self.door_states and self.door_states[d] not in [CrystalBarrier.Either, CrystalBarrier.Both]:
                self.door_states[d] = state

    def now_impossible(self, c_info, visited_states):
        if frozenset(self.connection_map.items()) in visited_states:
            return True
        if len(self.unconnected_doors) == 0 and self.unsatisfied_constraints:
            return True
        if len(self.unconnected_doors) == 0 and len(self.remaining_doors) > 0:
            return True

        if self.quick_door_matches_check(c_info):
            return True
        if not primary_portal_possible(self.connection_map, c_info):
            return True
        if not all(c.satisfied(self.connection_map, c_info.door_matches) for c in c_info.path_checks):
            return True
        if c_info.big_key and not c_info.big_key.satisfied(self.connection_map, c_info.door_matches):
            return True
        if self.some_door_never_reachable(c_info):
            return True

        remaining_set = set(self.remaining_doors)

        total_needed_per_type = defaultdict(list)
        forced_set = set()
        for constraint in self.unsatisfied_constraints:
            if constraint.type == ConstraintType.MustEnter:
                if all(d not in remaining_set and d not in self.unconnected_doors for d in constraint.doors):
                    return True
                if len(constraint.doors) == 1:
                    forced_door = constraint.doors[0]
                    if forced_door not in forced_set:  # a terminal can be both must-enter and dead-end
                        total_needed_per_type[hanger_key(forced_door)].append(forced_door)
                        forced_set.add(forced_door)
            elif constraint.type == ConstraintType.Crystal:
                if all(d not in self.remaining_doors for d in c_info.switch_doors):
                    if constraint.constraint.color == 'blue' and all(c == CrystalBarrier.Orange for d, c in self.unconnected_doors.items()):
                        return True
                    if constraint.constraint.color == 'orange' and all(c == CrystalBarrier.Blue for d, c in self.unconnected_doors.items()):
                        return True
                if self.color_access_missed(constraint, remaining_set):
                    return True
            elif constraint.type == ConstraintType.DeadEnd:
                forced_door = constraint.doors[0]
                if forced_door not in forced_set:  # a terminal can be both must-enter and dead-end
                    total_needed_per_type[hanger_key(forced_door)].append(forced_door)
                    forced_set.add(forced_door)
            elif constraint.type == ConstraintType.Portal:
                forced_door = constraint.doors[0]
                sector = c_info.door_sector_map[forced_door]
                if sector.portals and all(p.destination for p in sector.portals):
                    total_needed_per_type[hanger_key(forced_door)].append(forced_door)
                    forced_set.add(forced_door)
        forced_loop_doors = []
        for d in self.remaining_doors:
            sector = c_info.door_sector_map[d]
            if (len(sector.outstanding_doors) == 1 and d not in forced_set
                    and sector.portals and all(p.destination for p in sector.portals)):
                total_needed_per_type[hanger_key(d)].append(d)
                forced_set.add(d)
            # a two-way door whose partners are all in its own sector is a wasted loop; a pit landing on another
            # terminal of its own sector is not, since it satisfies that terminal
            if not is_one_way(d) and self.detect_forced_loop(d, remaining_set, c_info):
                forced_loop_doors.append(d)
        for sector in c_info.sector_list:
            if all(d in remaining_set for d in sector.outstanding_doors) and not sector.descriptor.dead_end and not all(p.dependent for p in sector.portals):
                doors_to_access = [d for d in sector.outstanding_doors if d not in forced_loop_doors and d in remaining_set]
                if len(doors_to_access) == 1 and doors_to_access[0] not in forced_set:
                    access_door = doors_to_access[0]
                    if hanger_from_door(access_door) is None:
                        return True  # the only way in is a pit source, which cannot be entered
                    total_needed_per_type[hanger_key(access_door)].append(access_door)
                    forced_set.add(access_door)
        available_per_type = defaultdict(list)
        for door in self.remaining_doors + list(self.unconnected_doors.keys()):
            if (door not in forced_set and door not in forced_loop_doors
               and (door in self.unconnected_doors or not c_info.door_sector_map[door].descriptor.is_neutral)
               and hook_from_door(door) is not None):  # a terminal cannot be left through
                available_per_type[hook_key(door)].append(door)
        for hanger, needed in total_needed_per_type.items():
            if len(available_per_type[hanger]) < len(needed):
                return True
        if self.check_for_forced_connections(available_per_type, total_needed_per_type, c_info):
            return True
        if self.detect_no_path_exists_for_forced(total_needed_per_type, c_info):
            return True

        # this is sector loop detection where all doors in a sector can only connect to another set of sectors
        # which can only connect back to the first
        for sector in c_info.sector_list:
            if sector.outstanding_doors and all(d in remaining_set for d in sector.outstanding_doors):
                init_match = [m for d in sector.outstanding_doors for m in c_info.door_matches[d]]
                # a portal door leads to the overworld, so a set reaching one is never closed
                if all(m not in self.unconnected_doors and not m.traversal_only for m in init_match):
                    possible_sectors = {c_info.door_sector_map[m] for m in init_match if m in remaining_set}
                    match_doors = [d for sec in possible_sectors for d in sec.outstanding_doors]
                    if all(b not in self.unconnected_doors for b in match_doors):
                        if all(m not in self.unconnected_doors and not m.traversal_only
                               for b in match_doors for m in c_info.door_matches[b]):
                            if all(c_info.door_sector_map[m] == sector for b in match_doors for m in c_info.door_matches[b] if m in remaining_set):
                                return True

        # branches vs dead-ends
        balance = len(self.unconnected_doors) - self.count_forced_loops(remaining_set, c_info)*2
        sectors_to_check = {c_info.door_sector_map[d] for d in remaining_set}
        for sector in sectors_to_check:
            balance += self.balance_term(sector, remaining_set, c_info)
        if balance < 0:
            return True

        # crystal switch death - self limited
        # if all(d not in self.unconnected_doors and d not in self.remaining_doors for d in c_info.switch_doors):
        #     if all()
        return False

    def color_access_missed(self, constraint, remaining_set):
        """Every door of the crystal constraint is connected and none got the color. An order rule, not a refutation:
        it keeps the search to orders that bring the color first, and misses a wiring whose color only arrives
        through the access door itself (a switch beyond it). Item 8's color model is the sound replacement."""
        return all(d not in remaining_set and d not in self.unconnected_doors for d in constraint.doors)

    def some_door_never_reachable(self, c_info):
        """Relaxed reachability bound over (door, crystal color): a remaining door that no sequence of connections can
        reach in either color makes the state impossible. Any compatible partner counts and partner counts are ignored,
        so it never rejects a solvable state."""
        blue, orange = 1, 2
        by_hanger, by_hook = c_info.door_type_index()
        colors = {}
        queue = deque()
        attach = defaultdict(int)  # hook type -> colors an unconnected door of that hook offers to hangers
        offer = defaultdict(int)  # hanger type -> colors an unconnected hanger brings to hooks of that type

        def add(door, bits):
            old = colors.get(door, 0)
            if bits and old | bits != old:
                colors[door] = old | bits
                queue.append((door, bits))

        def spread(table, key, bits, targets):
            old = table[key]
            if bits and old | bits != old:
                table[key] = old | bits
                for x in targets:
                    if x not in self.connection_map:
                        add(x, bits)

        for d, state in list(self.unconnected_doors.items()) + list(self.door_states.items()):
            add(d, crystal_bits(state))
        while queue:
            door, bits = queue.popleft()
            sector = c_info.door_sector_map.get(door)
            if sector is None:
                continue
            # walk the sector from this door, respecting barriers on the way
            for x, arrive, req in sector.descriptor.reachability.get(door, []):
                for c in (blue, orange):
                    if not bits & c or (req == CrystalBarrier.Blue and c == orange) or (req == CrystalBarrier.Orange and c == blue):
                        continue
                    # Both: reached in either color with no switch, so the color carries through
                    add(x, 3 if arrive == CrystalBarrier.Either
                        else blue if arrive == CrystalBarrier.Blue else orange if arrive == CrystalBarrier.Orange else c)
            for p in sector.portals:
                for enabled_door in c_info.dependent_lookup.get(p.door, []):
                    add(enabled_door, orange)  # re-entered from the overworld
            if door.type == DoorType.Terminal:
                continue  # a landing cannot be left through
            if door.type in [DoorType.Hole, DoorType.Warp]:
                barrier = pit_barrier(door)
                fall = 0
                for c in (blue, orange):
                    if bits & c and crystal_allows(barrier, CrystalBarrier.Blue if c == blue else CrystalBarrier.Orange):
                        fall |= 3 if barrier == CrystalBarrier.Either else crystal_bits(barrier) if barrier else c
                if door in self.connection_map:
                    add(self.connection_map[door], fall)
                else:
                    spread(attach, (Hook.PitWarp, 'pit'), fall, by_hanger[Hook.PitWarp])
                continue
            # two-way: cross into the actual partner, or any compatible unconnected partner
            if door in self.connection_map:
                add(self.connection_map[door], bits)
                continue
            if hook_from_door(door) is not None:
                spread(attach, hook_key(door), bits, [x for x in by_hanger[hook_key(door)] if not is_one_way(x)])
            if hanger_from_door(door) is not None:
                spread(offer, hanger_key(door), bits, [x for x in by_hook[hanger_key(door)] if not is_one_way(x)])
        return any(colors.get(d, 0) == 0 for d in self.remaining_doors)

    def quick_door_matches_check(self, c_info):
        if len(self.remaining_doors) == 0:
            return False
        reduced_matches = c_info.door_matches
        forced_set = set()
        changed = True
        while changed:
            changed = False
            reduced_matches = {d: list(m) for d, m in reduced_matches.items()}
            for door, matches in list(reduced_matches.items()):
                if door in self.connection_map or door in forced_set or door not in self.remaining_doors:
                    del reduced_matches[door]
                    continue
                reduced_matches[door] = [m for m in matches if m not in self.connection_map and m not in forced_set]
                if len(reduced_matches[door]) == 0:
                    return True  # found contradiction
                if len(reduced_matches[door]) == 1:
                    forced_set.add(door)
                    forced_set.add(reduced_matches[door][0])
                    changed = True
            larger_forced = Counter()
            tracker = defaultdict(list)
            for door, matches in reduced_matches.items():
                m_tuple = tuple(sorted(matches, key=lambda d: d.name))
                larger_forced[m_tuple] += 1
                tracker[m_tuple].append(door)
            for m_tuple, count in larger_forced.items():
                # counting holds only when the candidates are not themselves doors still to be matched: two such
                # doors can pair with each other and use up fewer candidates
                if any(m in reduced_matches for m in m_tuple):
                    continue
                if count > len(m_tuple):
                    return True  # found contradiction
                if count == len(m_tuple):
                    forced_set.update(tracker[m_tuple])
                    forced_set.update(m_tuple)
                    changed = True
        return False

    def check_for_forced_connections(self, available_per_type, total_needed_per_type, c_info):
        def init(t, a):
            new_t = defaultdict(list)
            new_t.update({k: list(v) for k, v in t.items()})
            new_a = defaultdict(list)
            new_a.update({k: list(v) for k, v in a.items()})
            return new_t, new_a

        transformed = True
        new_total_needed, new_available = init(total_needed_per_type, available_per_type)
        while transformed:
            transformed = False
            new_total_needed, new_available = init(new_total_needed, new_available)
            potentially_forced = [hanger for hanger, needed in new_total_needed.items() if len(new_available[hanger]) == len(needed) and len(needed) > 0]
            while potentially_forced:
                hanger = potentially_forced.pop()
                removals = []
                new_required, num_satisfied, needed = [], 0, None
                # a lone needed door whose only partners lie inside its own sector would be a wasted two-way loop;
                # a terminal fed by a pit in its own sector is fine once the sector is entered another way
                if (len(new_total_needed[hanger]) == 1 and not is_one_way(new_total_needed[hanger][0])
                        and len(c_info.door_sector_map[new_total_needed[hanger][0]].outstanding_doors) == 1):
                    needed = new_total_needed[hanger][0]  # a single-door sector is entered only through it
                    reachability = c_info.door_sector_map[needed].descriptor.reachability.get(needed, [])
                    if all(any(r[0] == d for r in reachability) for d in new_available[hanger]):
                        return True
                for d in new_available[hanger]:
                    if d in self.unconnected_doors or not self.plain_pass_through(d, c_info):
                        continue  # only a plain two-door sector has to be entered through its other door
                    reachability = c_info.door_sector_map[d].descriptor.reachability.get(d, [])
                    reach_me_count = sum(1 if any(triple[0]==d for triple in triple_list) else 0 for r, triple_list in c_info.door_sector_map[d].descriptor.reachability.items())
                    if reach_me_count == 2 and not all(r[0] in self.unconnected_doors for r in reachability):
                        potentials = [a for a, b, c in reachability if a != d
                                      and ((hook_from_door(a) is not None and a in new_available[hook_key(a)])
                                           or (hanger_from_door(a) is not None and a in new_total_needed[hanger_key(a)]))]
                        if len(potentials) == 1:
                            new_forced = potentials[0]
                            if hanger_from_door(new_forced) is None:
                                continue  # the pass-through would be entered by a pit source: not a usable transfer
                            if needed and self.detect_constraint_problems_when_forced(new_forced, [new_forced, d, needed], c_info):
                                return True
                            removals.append((hanger, d))
                            if hook_from_door(new_forced) is not None:
                                removals.append((hook_key(new_forced), new_forced))
                            new_required.append((hanger_key(new_forced), new_forced))
                            num_satisfied += 1
                if removals:
                    transformed = True
                    for h, r in removals:
                        if r in new_available[h]:
                            new_available[h].remove(r)
                    del new_total_needed[hanger][:num_satisfied]
                    for h, r in new_required:
                        if r not in new_total_needed[h]:
                            new_total_needed[h].append(r)
        for hanger, needed in new_total_needed.items():
            if len(new_available[hanger]) < len(needed):
                return True
        return False

    def closed_pair(self, a, b, sector):
        """Two doors of one sector that each lead only to the other: joining them reaches nothing new."""
        return self.reached_only_through(a, b, sector) and self.reached_only_through(b, a, sector)

    def reached_only_through(self, door, through, sector):
        """The door is in the sector, not reached, and no other way into the sector leads to it."""
        if door not in sector.outstanding_doors or door in self.unconnected_doors:
            return False
        reach = sector.descriptor.reachability
        return all(r in (door, through) for r, triples in reach.items() if any(x == door for x, _, _ in triples))

    @staticmethod
    def plain_pass_through(door, c_info):
        """The door's sector has exactly one other door, no other way in, and no barrier between the two."""
        sector = c_info.door_sector_map[door]
        if len(sector.outstanding_doors) != 2 or sector.portals:
            return False
        reach = sector.descriptor.reachability
        return (set(reach) == set(sector.outstanding_doors)
                and all(req == CrystalBarrier.Null for triples in reach.values() for _, _, req in triples))

    def detect_forced_loop(self, door, remaining_set, c_info):
        if door in remaining_set:
            my_sector = c_info.door_sector_map[door]
            if any(m in self.unconnected_doors for m in c_info.door_matches[door]):
                return False
            # a partner in a neutral sector, or one reached another way, leads on; only pairs closed on themselves
            # inside the sector make a wasted loop
            if all(self.closed_pair(door, m, my_sector) for m in c_info.door_matches[door]):
                return True
        return False

    def detect_constraint_problems_when_forced(self, new_forced_door, involved_doors, c_info):
        if new_forced_door in c_info.door_constraint_map:
            constraints = c_info.door_constraint_map[new_forced_door]
            # the check for self-locking crystal switches
            crystal_constraints = [c for c in constraints if ConstraintType.Crystal == c.type]
            for cc in crystal_constraints:
                unused_doors = [r for r in self.remaining_doors if r not in involved_doors]
                if all(s not in unused_doors for s in c_info.switch_doors):
                    if cc.constraint.color == 'blue' and all(c == CrystalBarrier.Orange for d, c in self.unconnected_doors.items()):
                        return True
                    if cc.constraint.color == 'orange' and all(c == CrystalBarrier.Blue for d, c in self.unconnected_doors.items()):
                        return True

    def detect_no_path_exists_for_forced(self, total_needed_per_type, c_info):
        forced_list = [n for needed in total_needed_per_type.values() for n in needed]
        # an unused portal door can still be attached to a lobby, which makes that lobby a way in
        portal_doors = [p for p in self.remaining_doors if p.traversal_only]
        for door in forced_list:
            connectable_doors, connected = [door], False
            visited = set(connectable_doors)
            while connectable_doors and not connected:
                next_door = connectable_doors.pop()
                if (next_door in self.unconnected_doors or any(can_connect(next_door, cand) for cand in self.unconnected_doors)
                        or any(p != next_door and valid_portal(next_door, p, c_info)
                               for p in portal_doors + [u for u in self.unconnected_doors if u.traversal_only])):
                    connected = True
                    break
                if next_door not in c_info.door_matches:
                    continue
                for match in c_info.door_matches[next_door]:
                    is_dead_end = match in c_info.door_constraint_map and any(c.type == ConstraintType.DeadEnd for c in c_info.door_constraint_map[match])
                    is_must_enter = match in c_info.door_constraint_map and any(c.type == ConstraintType.MustEnter and match in c.doors and len(c.doors) == 1 for c in c_info.door_constraint_map[match])
                    if match in self.unconnected_doors and not is_dead_end:
                        connected = True  # the match is reached already
                        break
                    # a match in the forced door's own sector counts: that part may be entered another way; the walk
                    # never steps back through the forced door itself, which starts visited
                    if not is_dead_end and not is_must_enter and match not in self.connection_map:
                        # see what can reach it
                        accessors = c_info.door_sector_map[match].descriptor.reachability
                        for r, triples in accessors.items():
                            if any(d == match for d, c, f in triples) and r not in visited and r != match:
                                if r in self.unconnected_doors or r in self.connection_map:
                                    connected = True  # a connected door lies in the reached part
                                    break
                                if r in c_info.restricted_doors:
                                    connected = True  # a pinned door is entered through its pin partner, which nothing else takes
                                    break
                                visited.add(r)
                                connectable_doors.append(r)
            if not connected:
                return True  # problem detected
        return False  # no problem


    def count_forced_loops(self, remaining_set, c_info):
        processed_doors = set()
        forced_loops = 0
        for door in self.unconnected_doors.keys():
            if door in processed_doors:
                continue
            if all(d not in remaining_set for d in c_info.door_matches[door]):
                forced_loops += 1
                processed_doors.add(door)
                processed_doors.update(c_info.door_matches[door])
        return forced_loops

