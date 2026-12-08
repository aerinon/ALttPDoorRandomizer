import RaceRandom as random
import collections
import itertools
import logging
import time

from BaseClasses import CrystalBarrier, DoorType, Hook, RegionType, Sector, Portal
from BaseClasses import hook_from_door, flooded_keys
from Regions import dungeon_events, flooded_keys_reverse
from source.dungeon.DropPortals import drop_parent_region, is_drop_portal, is_escape_builder, is_lobby_portal
from source.dungeon.DropPortals import landing_only_by_hole, region_overworld_side, sector_drop_portals
from source.dungeon.DungeonGenerationCommon import GenerationException, TransitivityUndecided, is_blind_escort_door
from source.dungeon.DungeonGenTransitivity import do_transitivity_check, find_transitivity_solution
from source.dungeon.DungeonGenSectorDesc import SectorDescriptor


def create_dungeon(builder, flags, world, player):
    proposed_map = generate_dungeon_find_proposal(builder, flags, world, player)
    builder.valid_proposal = proposed_map
    logging.getLogger('').debug(f'Final Connections: {builder.name}')
    queue = collections.deque(proposed_map.items())
    while len(queue) > 0:
        a, b = queue.popleft()
        if is_pit_source(a):
            connect_pit(a, b)  # one-way: no reverse entry to remove
        elif a == b or world.decoupledoors[player]:
            connect_doors_one_way(a, b)
        else:
            connect_doors(a, b)
            queue.remove((b, a))
    if len(builder.sectors) == 0:
        return Sector()
    available_sectors = list(builder.sectors)
    master_sector = available_sectors.pop()
    for sub_sector in available_sectors:
        master_sector.regions.extend(sub_sector.regions)
    master_sector.outstanding_doors.clear()
    master_sector.r_name_set = None
    return master_sector


def determine_entrance_regions(builder, flags, world, player):
    v_traps = flags.vanilla_traps
    builder_portals = [p for s in builder.sectors for p in s.portals]

    # customized portals and already fixed portal should have the assigned flag turned on
    entrance_regions = []
    if any('Sewer Access Portal' in s.region_set() for s in builder.sectors):
        p = Portal(player, 'Sewers Access', world.get_door('Enter HC (Sewers)', 1), 0, 0, -1)
        builder_portals.append(p)

    std_flag = world.mode[player] == 'standard'
    hc_flag = std_flag and builder.name == 'Hyrule Castle'
    rupee_bow_flag = hc_flag and world.bow_mode[player].startswith('retro')  # rupee bow
    bk_shuffle = bk_shuffle_lobbies_allowed(builder, world, player)

    # a pinned layout routes nothing, so every portal is a way in
    if all(p.assigned for p in builder_portals) and not any(s.outstanding_doors for s in builder.sectors):
        entrance_regions = [p.door.entrance.parent_region for p in builder_portals]
        return add_drop_entrances(entrance_regions, builder, std_flag, world, player)

    if len(builder_portals) == 1:  # only one access
        destination_portals, non_destination_portals = [], builder_portals
    else:
        destination_portals = [p for p in builder_portals if p.destination]
        non_destination_portals = [p for p in builder_portals if not p.destination]

    # one portal lobby per room (as Transitivity's portal_rooms), counting lobbies portals already have
    taken_rooms = {p.door.roomIndex for s in builder.sectors for p in s.portals
                   if p.door is not None and not p.door.traversal_only and p.door.roomIndex >= 0}
    master_door_list = []
    for sector in builder.sectors:
        for d in sector.outstanding_doors:
            if d.portalAble and d.roomIndex not in taken_rooms and not is_blind_escort_door(d, world, player):
                master_door_list.append(d)

    # primary candidates
    primary_candidates = find_portal_candidates(master_door_list, v_traps, standard=hc_flag, rupee_bow=rupee_bow_flag, bk_shuffle=bk_shuffle)
    # destination portals
    for portal in destination_portals:
        if not portal.assigned:
            # destination portals can ignore bk_shuffle reqs
            candidates = find_portal_candidates(master_door_list, v_traps, True, True, standard=std_flag, rupee_bow=rupee_bow_flag, bk_shuffle=True)
            if len(primary_candidates) == 1:
                candidates = [x for x in candidates if x not in primary_candidates]
            # possible todo: check for transitivity using primary_candidates minus the chosen destination candidate
            assign_portal_candidate(builder, candidates, entrance_regions, master_door_list, portal, flags, False)
            primary_candidates = [x for x in primary_candidates if x != portal.door]

    # primary portal
    primary_candidates = [p for p in non_destination_portals if p.dependent is None]
    if len(primary_candidates) == 0 and len(non_destination_portals) == 1:
        primary_candidates = non_destination_portals

    def try_primary(portal):
        if portal.assigned:
            record_entrance_regions(entrance_regions, portal)
            return True
        candidates = find_portal_candidates(master_door_list, v_traps, standard=hc_flag, rupee_bow=rupee_bow_flag, bk_shuffle=bk_shuffle)
        candidate = find_passing_candidate(builder, candidates, portal, flags)
        if candidate is None:
            return False
        link_portal_candidate(builder, candidate, entrance_regions, master_door_list, portal, flags)
        return True

    primary_portal = choose_primary_portal(primary_candidates, try_primary, builder.name)
    non_destination_portals.remove(primary_portal)

    # dead-end-able portals: the primary's lobby is a way to the big key, so these may need it (bk_shuffle_req)
    for portal in non_destination_portals:
        if not portal.assigned:
            candidates = find_portal_candidates(master_door_list, v_traps, False, True,
                                                standard=hc_flag, rupee_bow=rupee_bow_flag, bk_shuffle=True)
            candidate = assign_portal_candidate(builder, candidates, entrance_regions, master_door_list, portal, flags)
            if candidate.deadEnd:
                if candidate.passage:
                    portal.destination = True
                else:
                    portal.deadEnd = True
        else:
            record_entrance_regions(entrance_regions, portal)

    return add_drop_entrances(entrance_regions, builder, std_flag, world, player)


def add_drop_entrances(entrance_regions, builder, std_flag, world, player):
    """Adds each hole's Drop Portal whose overworld side is reachable (gated ones open during exploration)."""
    escape = is_escape_builder(builder.name, std_flag)
    for region in (r for s in builder.sectors for r in sector_drop_portals(s)):
        if not escape or landing_only_by_hole(region, builder.sectors):
            parent_region = drop_parent_region(region)
            if parent_region is not None and parent_region.name not in world.inaccessible_regions[player]:
                entrance_regions.append(region)
    return entrance_regions


def bk_shuffle_lobbies_allowed(builder, world, player):
    """Whether a lobby that needs the big key to be placeable anywhere (bk_shuffle_req) may hold the primary portal."""
    return (world.bigkeyshuffle[player]  # big key can be anywhere
            or world.pottery[player] not in ['none', 'cave']  # pottery item can have the big key
            or world.door_type_mode[player] in ['big', 'all', 'chaos']  # big key doors are shuffled
            or builder.split_flag)  # as in Transitivity's primary_lobby


def choose_primary_portal(primary_candidates, try_portal, builder_name):
    """The primary portal: the first of the portals that may be primary, in random order, that try_portal assigns (a
    door that is not a dead end and passes Transitivity). Transitivity promises only that one of them can be."""
    first = random.choice(primary_candidates) if len(primary_candidates) > 1 else primary_candidates[0]
    if try_portal(first):
        return first
    rest = [p for p in primary_candidates if p is not first]
    random.shuffle(rest)
    for portal in rest:
        if try_portal(portal):
            return portal
    raise GenerationException(f'No valid portal candidates for {builder_name}')


def find_passing_candidate(builder, candidates, portal, flags):
    """A random candidate whose connection to the portal passes Transitivity, or None when every candidate fails. A
    candidate the model cannot decide is passed over; if no other candidate passes, that undecided check is raised."""
    undecided = None
    while candidates:
        candidate = random.choice(candidates)
        try:
            if do_transitivity_check(builder, builder.sectors, flags, [(candidate, portal.door)]):
                return candidate
        except TransitivityUndecided as e:
            undecided = e
        candidates.remove(candidate)
    if undecided is not None:
        raise undecided
    return None


def assign_portal_candidate(builder, candidates, entrance_regions, master_door_list, portal, flags, record_portal=True):
    candidate = find_passing_candidate(builder, candidates, portal, flags)
    if candidate is None:
        raise GenerationException(f'No valid portal candidates for {builder.name}')
    return link_portal_candidate(builder, candidate, entrance_regions, master_door_list, portal, flags, record_portal)


def link_portal_candidate(builder, candidate, entrance_regions, master_door_list, portal, flags, record_portal=True):
    logger = logging.getLogger('')
    master_door_list.remove(candidate)
    master_door_list[:] = [x for x in master_door_list if x.roomIndex != candidate.roomIndex]
    logger.debug(f' Portal Link {portal.name} <-> {candidate.name}')
    connect_doors(portal.door, candidate)
    if record_portal and portal.dependent is None:
        entrance_regions.append(candidate.entrance.parent_region)
    clean_up_outstanding_doors(builder, portal.door)
    portal.change_door(candidate)
    portal.assigned = True
    if portal.door.blocked:
        portal.door.blocked = False
    clean_up_outstanding_portal_doors(builder, candidate, portal, flags.vanilla_traps)
    return candidate


def record_entrance_regions(entrance_regions, portal, record_portal=True):
    if record_portal and portal.dependent is None:
        entrance_regions.append(portal.door.entrance.parent_region)


def clean_up_outstanding_doors(builder, door):
    for sector in builder.sectors:
        if door in sector.outstanding_doors:
            sector.outstanding_doors = [d for d in sector.outstanding_doors if d != door]


def clean_up_outstanding_portal_doors(builder, door, portal, v_trap_flag):
    for sector in builder.sectors:
        if door in sector.outstanding_doors:
            sector.outstanding_doors = [d for d in sector.outstanding_doors if d != door]
            sector.portals.append(portal)
            sector.descriptor = SectorDescriptor(sector, v_trap_flag)


def find_portal_candidates(door_list, vanilla_traps, need_passage=False, dead_end_allowed=False, standard=False, rupee_bow=False, bk_shuffle=False):
    ret = [x for x in door_list if not vanilla_traps or not x.blocked or is_boss_trap(x)]
    # bk_shuffle for desert tiles 2
    if not bk_shuffle:
        ret = [x for x in ret if not x.bk_shuffle_req]
    if need_passage:
        ret = [x for x in ret if x.passage]
    if not dead_end_allowed:
        ret = [x for x in ret if not x.deadEnd]
    if standard:
        ret = [x for x in ret if not x.standard_restricted]
    if rupee_bow:
        ret = [x for x in ret if not x.rupee_bow_restricted]
    if len(ret) == 0 and len(door_list) == 1:
        return door_list
    return ret


# this is currently okay for now
def is_boss_trap(d):
    return ' Boss ' in d.name or ' Agahnim ' in d.name or d.name in ['Skull Spike Corner SW']

def generate_dungeon_find_proposal(builder, flags, world, player):
    logger = logging.getLogger('')
    name = builder.name
    logger.debug(f'Generating Dungeon: {name}')
    entrance_regions = determine_entrance_regions(builder, flags, world, player)
    doors_to_connect, idx = {}, 0
    all_regions = set()
    bk_special = False
    for sector in builder.sectors:
        for door in sector.outstanding_doors:
            doors_to_connect[door.name] = door, idx
            idx += 1
        all_regions.update(sector.regions)
        bk_special |= check_for_special(sector.regions)
    finished = False
    # flag if standard and this is hyrule castle
    paths = determine_paths_for_dungeon(world, player, all_regions, name)
    proposed_map = create_random_proposal(doors_to_connect, world, player)
    itr = 0
    hash_code = proposal_hash(doors_to_connect, proposed_map)
    hash_code_set = set()
    start = time.time()
    while not finished:
        if itr > SEARCH_LIMIT:
            proposed_map = witness_layout(builder, flags, doors_to_connect, all_regions, paths, entrance_regions,
                                          bk_special, world, player)
            if proposed_map is None:
                elapsed = time.time() - start
                raise GenerationException(f'Generation taking too long. {elapsed}. Ref {name}')
            return proposed_map
        if hash_code in hash_code_set:
            proposed_map = create_random_proposal(doors_to_connect, world, player)
            hash_code = proposal_hash(doors_to_connect, proposed_map)
        if hash_code not in hash_code_set:
            hash_code_set.add(hash_code)
            explored_state = explore_proposal(builder, entrance_regions, all_regions, proposed_map, doors_to_connect,
                                              bk_special, world, player)
            if check_valid(builder, explored_state, proposed_map, doors_to_connect, all_regions,
                           paths, entrance_regions, bk_special, world, player):
                finished = True
            else:
                proposed_map, hash_code = modify_proposal(proposed_map, explored_state, doors_to_connect,
                                                          hash_code_set, world, player)
        itr += 1
    return proposed_map


SEARCH_LIMIT = 2000  # ordinary dungeons need at most a few hundred proposals; past this, the witness decides
WITNESS_LAYOUTS = 2000  # completions of the witness tried before giving up


def witness_layout(builder, flags, doors_to_connect, all_regions, paths, entrance_regions, bk_special, world, player):
    """The layout Transitivity finds for these sectors, if the stitcher accepts it. Transitivity leaves doors of
    neutral sectors unconnected; those are paired among themselves or spliced into a witness connection."""
    if world.decoupledoors[player]:
        return None
    solution = find_transitivity_solution(builder, builder.sectors, flags)
    if solution is None:
        return None
    doors = {door for door, idx in doors_to_connect.values()}
    witness = {a: b for a, b in solution.state.connection_map.items()
               if a in doors and b in doors and not is_terminal(a)}
    sector_of = {d: s for s in builder.sectors for d in s.outstanding_doors}
    missing = sorted((d for d in doors if d not in witness and not is_terminal(d)), key=lambda d: d.name)
    for proposal in itertools.islice(witness_completions(witness, missing, sector_of), WITNESS_LAYOUTS):
        state = explore_proposal(builder, entrance_regions, all_regions, proposal, doors_to_connect, bk_special,
                                 world, player)
        if check_valid(builder, state, proposal, doors_to_connect, all_regions, paths, entrance_regions, bk_special,
                       world, player):
            return proposal
    return None


def witness_completions(witness, missing, sector_of):
    """Every way to connect the missing doors: splice two missing doors of one sector into a witness connection
    (x-y becomes x-a, b-y), which puts the sector on an existing path, or pair a missing door with another."""
    if not missing:
        yield witness
        return
    a, rest = missing[0], missing[1:]
    connections = sorted(((x, y) for x, y in witness.items()
                          if not is_pit_source(x) and not is_pit_source(y) and witness.get(y) is x),
                         key=lambda pr: (pr[0].name, pr[1].name))
    for b in rest:
        if sector_of[b] is sector_of[a]:
            remaining = [d for d in rest if d is not b]
            for x, y in connections:
                if pairable(x, a) and pairable(b, y):
                    yield from witness_completions({**witness, x: a, a: x, b: y, y: b}, remaining, sector_of)
    for b in rest:
        if pairable(a, b):
            yield from witness_completions({**witness, a: b, b: a}, [d for d in rest if d is not b], sector_of)


def pairable(a, b):
    ha, hb = hook_from_door(a), hook_from_door(b)
    return ha is not None and hb is not None and type_map[ha] == hb


def create_random_proposal(doors_to_connect, world, player):
    logger = logging.getLogger('')
    hooks = [Hook.North, Hook.South, Hook.East, Hook.West, Hook.Stairs]
    primary_bucket = collections.defaultdict(list)
    secondary_bucket = collections.defaultdict(list)
    for name, door in doors_to_connect.items():
        door, idx = door
        if is_pit_source(door) or is_terminal(door):
            continue  # paired by propose_pits
        primary_bucket[hook_from_door(door)].append(door)
        secondary_bucket[hook_from_door(door)].append(door)
    proposal = propose_pits(doors_to_connect)
    while True:
        hooks_left, left = [], 0
        for hook in hooks:
            hook_len = len(primary_bucket[hook])
            if hook_len > 0:
                hooks_left.append(hook)
                left += hook_len
        if left == 0:
            return proposal
        next_hook = random.choice(hooks_left)
        primary_door = random.choice(primary_bucket[next_hook])
        opp_hook, secondary_door = type_map[next_hook], None
        while (secondary_door is None or (secondary_door == primary_door and not world.door_self_loops[player])
               or decouple_check(primary_bucket[next_hook], secondary_bucket[opp_hook],
                                 primary_door, secondary_door, world, player)):
            secondary_door = random.choice(secondary_bucket[opp_hook])
        proposal[primary_door] = secondary_door
        primary_bucket[next_hook].remove(primary_door)
        secondary_bucket[opp_hook].remove(secondary_door)
        if primary_door != secondary_door and not world.decoupledoors[player]:
            proposal[secondary_door] = primary_door
            primary_bucket[opp_hook].remove(secondary_door)
            secondary_bucket[next_hook].remove(primary_door)
            logger.debug(f'  Linking {primary_door.name} <-> {secondary_door.name}')
        else:
            logger.debug(f'  Linking {primary_door.name} -> {secondary_door.name}')


def decouple_check(primary_list, secondary_list, primary_door, secondary_door, world, player):
    if world.decoupledoors[player] and len(primary_list) == 2 and len(secondary_list) == 2:
        primary_alone = next(d for d in primary_list if d != primary_door)
        secondary_alone = next(d for d in secondary_list if d != secondary_door)
        return primary_alone == secondary_alone
    return False


def proposal_hash(doors_to_connect, proposed_map):
    hash_code = ''
    for name, door_pair in doors_to_connect.items():
        door, idx = door_pair
        if is_terminal(door):
            continue  # a pit is a one-way entry keyed by its source
        hash_code += str(idx) + str(doors_to_connect[proposed_map[door].name][1])
    return hash_code


def modify_proposal(proposed_map, explored_state, doors_to_connect, hash_code_set, world, player):
    logger = logging.getLogger('')
    hash_code, itr = None, 0
    while hash_code is None or hash_code in hash_code_set:
        if itr > 1000:
            proposed_map = create_random_proposal(doors_to_connect, world, player)
            hash_code = proposal_hash(doors_to_connect, proposed_map)
            return proposed_map, hash_code
        visited_bucket = collections.defaultdict(list)
        unvisted_bucket = collections.defaultdict(list)
        visited_choices = []
        unvisted_count = 0
        for door_one, door_two in proposed_map.items():
            if door_one in explored_state.visited_doors:
                visited_bucket[hook_from_door(door_one)].append(door_one)
                visited_choices.append(door_one)
            else:
                unvisted_bucket[hook_from_door(door_one)].append(door_one)
                unvisted_count += 1
        if unvisted_count == 0:
            # something is wrong beyond connectedness, crystal switch puzzle or bk layout - reshuffle
            proposed_map = create_random_proposal(doors_to_connect, world, player)
            hash_code = proposal_hash(doors_to_connect, proposed_map)
            return proposed_map, hash_code

        attempt, opp_hook = None, None
        opp_hook_len, possible_swaps = 0, list(visited_choices)
        while opp_hook_len == 0:
            if len(possible_swaps) == 0:
                break
            attempt = random.choice(possible_swaps)
            possible_swaps.remove(attempt)
            if is_pit_source(attempt):
                opp_hook_len = len(unvisited_terminals(proposed_map, explored_state))
                continue
            opp_hook = type_map[hook_from_door(attempt)]
            opp_hook_len = len(unvisted_bucket[opp_hook])
        if opp_hook_len == 0:
            itr += 1
            continue
        if is_pit_source(attempt):
            swap_pit(proposed_map, attempt, random.choice(unvisited_terminals(proposed_map, explored_state)))
            hash_code = proposal_hash(doors_to_connect, proposed_map)
            itr += 1
            continue
        unvisted_bucket[opp_hook].sort(key=lambda d: d.name)
        new_door = random.choice(unvisted_bucket[opp_hook])
        old_target = proposed_map[attempt]
        if not world.decoupledoors[player]:
            old_attempt = proposed_map[new_door]
        else:
            old_attempt = next(x for x in proposed_map if proposed_map[x] == new_door)
        # ensure nothing gets messed up when something loops with itself
        if attempt == old_target and old_attempt == new_door:
            old_attempt = new_door
            old_target = attempt
        elif attempt == old_target:
            old_target = old_attempt
        elif old_attempt == new_door:
            old_attempt = old_target
        proposed_map[attempt] = new_door
        proposed_map[old_attempt] = old_target
        if not world.decoupledoors[player]:
            proposed_map[old_target] = old_attempt
            proposed_map[new_door] = attempt
        hash_code = proposal_hash(doors_to_connect, proposed_map)
        itr += 1

    if is_pit_source(attempt):
        logger.debug(f'   Re-landing {attempt.name} -> {proposed_map[attempt].name}')
    elif not world.decoupledoors[player]:
        logger.debug(f'   Re-linking {attempt.name} <-> {new_door.name}')
        logger.debug(f'   Re-linking {old_attempt.name} <-> {old_target.name}')
    else:
        logger.debug(f'   Re-Linking {attempt.name} -> {new_door.name}')
        logger.debug(f'   Re-Linking {old_attempt.name} -> {old_target.name}')
    return proposed_map, hash_code


def explore_proposal(builder, entrance_regions, all_regions, proposed_map, valid_doors, bk_special, world, player):
    start = ExplorationState(dungeon=builder.name)
    bk_relevant = (world.door_type_mode[player] == 'original' and not world.bigkeyshuffle[player] and not builder.split_flag) or bk_special
    start.big_key_special = bk_special
    gated = gated_drop_portals(builder, world, player)
    regions = list(entrance_regions)
    while True:
        original_state = extend_reachable_state_lenient(regions, start, proposed_map,
                                                        all_regions, valid_doors, bk_relevant, world, player)
        visited = set(original_state.visited_blue) | set(original_state.visited_orange)
        opened = [r for r in opened_drop_portals(gated, visited) if r not in regions]
        if not opened:
            return original_state
        regions.extend(opened)  # leaving onto a hole's overworld region makes the hole a way back in


def gated_drop_portals(builder, world, player):
    """(Drop Portal, overworld parent) for each of the builder's holes whose overworld side is reached only by leaving
    through a portal; as in Transitivity, none in standard's escape builders."""
    if is_escape_builder(builder.name, world.mode[player] == 'standard'):
        return []
    gated = []
    for region in (r for s in builder.sectors for r in sector_drop_portals(s)):
        parent = drop_parent_region(region)
        if parent is not None and parent.name in world.inaccessible_regions[player]:
            gated.append((region, parent))
    return gated


def opened_drop_portals(gated, visited):
    """The gated Drop Portals whose overworld side a visited lobby portal leads out onto."""
    outside = {region_overworld_side(r) for r in visited if is_lobby_portal(r)}
    return [region for region, parent in gated if parent in outside]


def check_valid(builder, exploration_state, proposed_map, doors_to_connect, all_regions,
                paths, entrance_regions, bk_special, world, player):
    all_visited = set()
    all_visited.update(exploration_state.visited_blue)
    all_visited.update(exploration_state.visited_orange)
    rooms = {r for r in all_regions if not is_drop_portal(r)}  # a Drop Portal is an entry, not a room to reach
    if len(rooms.difference(all_visited)) > 0:
        return False
    if not valid_paths(builder, paths, entrance_regions, doors_to_connect, all_regions, proposed_map,
                       bk_special, world, player):
        return False
    return True


def determine_if_bk_needed(sector, split_dungeon, bk_special, world, player):
    if not split_dungeon or bk_special:
        for region in sector.regions:
            for ext in region.exits:
                door = world.check_for_door(ext.name, player)
                if door is not None and door.bigKey:
                    return True
    return False


def check_for_special(regions):
    for region in regions:
        for loc in region.locations:
            if loc.forced_big_key():
                return True
    return False


def valid_paths(builder, paths, entrance_regions, valid_doors, all_regions, proposed_map, bk_special, world, player):
    for path in paths:
        if type(path) is tuple:
            target = path[1]
            start_regions = []
            for region in all_regions:
                if path[0] == region.name:
                    start_regions.append(region)
                    break
        else:
            target = path
            start_regions = entrance_regions
        if not valid_path(builder, start_regions, target, valid_doors, proposed_map, all_regions,
                          bk_special, world, player):
            return False
    return True


def valid_path(builder, starting_regions, target, valid_doors, proposed_map, all_regions, bk_special, world, player):
    target_regions = set()
    if type(target) is not list:
        for region in all_regions:
            if target == region.name:
                target_regions.add(region)
                break
    else:
        for region in all_regions:
            if region.name in target:
                target_regions.add(region)

    start = ExplorationState(dungeon=builder.name)
    bk_relevant = (world.door_type_mode[player] == 'original' and not world.bigkeyshuffle[player] and not builder.split_flag) or bk_special
    start.big_key_special = bk_special
    # the escape can't leave the castle (rain state), so its paths stay inside
    escape = is_escape_builder(builder.name, world.mode[player] == 'standard')
    original_state = extend_reachable_state_lenient(starting_regions, start, proposed_map, all_regions,
                                                    valid_doors, bk_relevant, world, player, overworld=not escape)

    for exp_door in original_state.unattached_doors:
        if not exp_door.door.blocked or exp_door.door.trapFlag != 0:
            return True  # outstanding connection possible
    for target in target_regions:
        if original_state.visited_at_all(target):
            return True
    return False  # couldn't find an outstanding door or the target


boss_path_checks = ['Eastern Boss', 'Desert Boss', 'Hera Boss', 'Tower Agahnim 1', 'PoD Boss', 'Swamp Boss',
                    'Skull Boss', 'Ice Boss', 'Mire Boss', 'TR Boss', 'GT Agahnim 2']

# pinball is allowed to orphan you
drop_path_checks = ['Skull Pinball', 'Skull Pot Circle', 'Skull Left Drop', 'Skull Back Drop', 'Sewers Rat Path']


def determine_paths_for_dungeon(world, player, all_regions, name):
    all_r_names = set(x.name for x in all_regions)
    paths = []
    non_hole_portals = []
    for portal in world.dungeon_portals[player]:
        if portal.door.entrance.parent_region in all_regions:
            non_hole_portals.append(portal.door.entrance.parent_region.name)
            if portal.destination:
                paths.append(portal.door.entrance.parent_region.name)
    if world.mode[player] == 'standard':
        if name == 'Hyrule Castle':
            paths.append(('Hyrule Dungeon Cellblock', 'Sanctuary'))  # note difference here
        if name == 'Hyrule Castle Dungeon':
            paths.append(('Hyrule Dungeon Cellblock', 'Hyrule Castle Throne Room'))
        if name == 'Hyrule Castle Sewers':
            # the escape enters the sewers from the throne room; other portals (East/West) can't stand in for it
            sewer_access = world.get_door('Enter HC (Sewers)', player).dest
            if sewer_access is not None:
                paths.append((sewer_access.entrance.parent_region.name, 'Sanctuary'))
        if name in ['Hyrule Castle', 'Hyrule Castle Dungeon']:
            paths.append('Hyrule Dungeon Cellblock')
            entrance = next(x for x in world.dungeon_portals[player] if x.name == 'Hyrule Castle South')
            paths.append((entrance.door.entrance.parent_region.name, 'Hyrule Dungeon Cellblock'))  # escape starts at the south lobby
            # todo: in non-er, we can use the other portals too
            paths.append(('Hyrule Dungeon Cellblock', entrance.door.entrance.parent_region.name))
            paths.append(('Hyrule Castle Throne Room', [entrance.door.entrance.parent_region.name,
                                                        'Hyrule Dungeon Cellblock']))
    if world.doorShuffle[player] in ['basic'] and name == 'Thieves Town':
        paths.append('Thieves Attic Window')
    elif 'Thieves Attic Window' in all_r_names:
        paths.append('Thieves Attic Window')
    for boss in boss_path_checks:
        if boss in all_r_names:
            paths.append(boss)
    if 'Thieves Boss' in all_r_names:
        paths.append('Thieves Boss')
        if world.get_dungeon("Thieves Town", player).boss.enemizer_name == 'Blind':
            paths.append(('Thieves Blind\'s Cell', 'Thieves Boss'))
    # Needs support in the transitivity algorithm - otherwise portals like Bob's chest are valid and these always fail
    # for drop_check in drop_path_checks:
    #     if drop_check in all_r_names:
    #         paths.append((drop_check, non_hole_portals))
    return paths


def convert_regions(region_names, world, player):
    region_list = []
    for name in region_names:
        region_list.append(world.get_region(name, player))
    return region_list


type_map = {
    Hook.Stairs: Hook.Stairs,
    Hook.North: Hook.South,
    Hook.South: Hook.North,
    Hook.West: Hook.East,
    Hook.East: Hook.West
}


def connect_doors(a, b):
    # Return on unsupported types.
    if a.type in [DoorType.Hole, DoorType.Warp, DoorType.Interior, DoorType.Logical]:
        return
    # Connect supported types
    if a.type in [DoorType.Normal, DoorType.SpiralStairs, DoorType.Open, DoorType.StraightStairs, DoorType.Ladder]:
        connect_two_way(a.entrance, b.entrance)
        dep_doors, target = [], None
        if len(a.dependents) > 0:
            dep_doors, target = a.dependents, b
        elif len(b.dependents) > 0:
            dep_doors, target = b.dependents, a
        if target is not None:
            target_region = target.entrance.parent_region
            for dep in dep_doors:
                connect_simple_door(dep, target_region)
        return
    # If we failed to account for a type, panic
    raise RuntimeError('Unknown door type ' + a.type.name)


def connect_doors_one_way(a, b):
    # Return on unsupported types.
    if a.type in [DoorType.Hole, DoorType.Warp, DoorType.Interior, DoorType.Logical]:
        return
    # Connect supported types
    if a.type in [DoorType.Normal, DoorType.SpiralStairs, DoorType.Open, DoorType.StraightStairs, DoorType.Ladder]:
        connect_one_way(a.entrance, b.entrance)
        dep_doors, target = [], None
        if len(a.dependents) > 0:
            dep_doors, target = a.dependents, b
        if target is not None:
            target_region = target.entrance.parent_region
            for dep in dep_doors:
                connect_simple_door(dep, target_region)
        return
    # If we failed to account for a type, panic
    raise RuntimeError('Unknown door type ' + a.type.name)


def connect_two_way(entrance, ext):

    # if these were already connected somewhere, remove the backreference
    if entrance.connected_region is not None:
        entrance.connected_region.entrances.remove(entrance)
    if ext.connected_region is not None:
        ext.connected_region.entrances.remove(ext)

    entrance.connect(ext.parent_region)
    ext.connect(entrance.parent_region)
    logging.getLogger('').debug(f'Conn: {entrance.name} <-> {ext.name}')
    if entrance.parent_region.dungeon:
        ext.parent_region.dungeon = entrance.parent_region.dungeon
    x = entrance.door
    y = ext.door
    if x is not None:
        x.dest = y
    if y is not None:
        y.dest = x


def connect_one_way(entrance, ext):

    # if these were already connected somewhere, remove the backreference
    if entrance.connected_region is not None:
        entrance.connected_region.entrances.remove(entrance)

    entrance.connect(ext.parent_region)
    logging.getLogger('').debug(f'Con: {entrance.name} -> {ext.parent_region.name}')
    if entrance.parent_region.dungeon:
        ext.parent_region.dungeon = entrance.parent_region.dungeon
    x = entrance.door
    if x is not None:
        x.dest = ext.door


def connect_simple_door(exit_door, region):
    exit_door.entrance.connect(region)
    exit_door.dest = region


def is_pit_source(door):
    return door.type in [DoorType.Hole, DoorType.Warp]


def is_terminal(door):
    return door.type == DoorType.Terminal


def landing_region(terminal):
    return terminal.entrance.parent_region


def proposal_key(door):
    """A pit group is one edge: every physical source is proposed and explored through its representative."""
    return door.group_rep if is_pit_source(door) and door.group_rep is not None else door


def proposed_target(door, proposed_map, world, player):
    """Region reached by leaving through door under the proposal, or its existing connection."""
    key = proposal_key(door)
    if key in proposed_map:
        partner = proposed_map[key]
        if is_terminal(partner):
            return landing_region(partner)  # a terminal's entrance is not a region exit
        return world.get_entrance(partner.name, player).parent_region
    return world.get_entrance(door.name, player).connected_region


def propose_pits(doors_to_connect):
    """Randomly lands each pit group (by representative) on its own terminal; pits and warps share one pool."""
    sources = [d for d, idx in doors_to_connect.values() if is_pit_source(d)]
    terminals = [d for d, idx in doors_to_connect.values() if is_terminal(d)]
    if len(sources) != len(terminals):
        raise GenerationException(f'{len(sources)} pit groups but {len(terminals)} terminals; balance should match them')
    random.shuffle(terminals)
    return dict(zip(sources, terminals))


def unvisited_terminals(proposed_map, explored_state):
    return [t for s, t in proposed_map.items() if is_pit_source(s) and not explored_state.visited_at_all(landing_region(t))]


def swap_pit(proposed_map, source, terminal):
    """Lands source on terminal; the group that held terminal takes source's old terminal."""
    other = next(s for s, t in proposed_map.items() if t == terminal and is_pit_source(s))
    proposed_map[other], proposed_map[source] = proposed_map[source], terminal


def connect_pit(source, terminal):
    """Connects every physical source of the group to the terminal's landing region (one-way)."""
    landing = landing_region(terminal)
    for member in source.group_members or [source]:
        member.entrance.connect(landing)
        member.dest = landing
        member.pit_terminal = terminal
    terminal.dest = landing
    logging.getLogger('').debug(f'Pit: {source.name} group -> {terminal.name}')


special_big_key_doors = ['Hyrule Dungeon Cellblock Door', "Thieves Blind's Cell Door"]
std_special_big_key_doors = ['Hyrule Castle Throne Room Tapestry'] + special_big_key_doors


def get_special_big_key_doors(world, player):
    if world.mode[player] == 'standard':
        return std_special_big_key_doors
    return special_big_key_doors


class ExplorationState(object):

    def __init__(self, init_crystal=CrystalBarrier.Orange, dungeon=None):

        self.unattached_doors = []
        self.avail_doors = []
        self.event_doors = []

        self.visited_orange = []
        self.visited_blue = []
        self.visited_doors = set()
        self.events = set()
        self.crystal = init_crystal

        # key region stuff
        self.door_krs = {}

        # key validation stuff
        self.small_doors = []
        self.big_doors = []
        self.opened_doors = []
        self.big_key_opened = False
        self.big_key_special = False

        self.found_locations = []
        self.ttl_locations = 0
        self.used_locations = 0
        self.key_locations = 0
        self.used_smalls = 0
        self.bk_found = set()

        self.non_door_entrances = []
        self.dungeon = dungeon
        self.pinball_used = False

    def copy(self):
        ret = ExplorationState(dungeon=self.dungeon)
        ret.unattached_doors = list(self.unattached_doors)
        ret.avail_doors = list(self.avail_doors)
        ret.event_doors = list(self.event_doors)
        ret.visited_orange = list(self.visited_orange)
        ret.visited_blue = list(self.visited_blue)
        ret.events = set(self.events)
        ret.crystal = self.crystal
        ret.door_krs = self.door_krs.copy()

        ret.small_doors = list(self.small_doors)
        ret.big_doors = list(self.big_doors)
        ret.opened_doors = list(self.opened_doors)
        ret.big_key_opened = self.big_key_opened
        ret.big_key_special = self.big_key_special
        ret.ttl_locations = self.ttl_locations
        ret.key_locations = self.key_locations
        ret.used_locations = self.used_locations
        ret.used_smalls = self.used_smalls
        ret.found_locations = list(self.found_locations)
        ret.bk_found = set(self.bk_found)

        ret.non_door_entrances = list(self.non_door_entrances)
        ret.dungeon = self.dungeon
        ret.pinball_used = self.pinball_used
        return ret

    def next_avail_door(self):
        self.avail_doors.sort(key=lambda x: 0 if x.flag else 1 if x.door.bigKey else 2)
        exp_door = self.avail_doors.pop()
        self.crystal = exp_door.crystal
        return exp_door

    def visit_region(self, region, key_region=None, key_checks=False, bk_relevant=False):
        if region.type != RegionType.Dungeon:
            self.crystal = CrystalBarrier.Orange
        if self.crystal == CrystalBarrier.Either:
            if region not in self.visited_blue:
                self.visited_blue.append(region)
            if region not in self.visited_orange:
                self.visited_orange.append(region)
        elif self.crystal == CrystalBarrier.Orange:
            self.visited_orange.append(region)
        elif self.crystal == CrystalBarrier.Blue:
            self.visited_blue.append(region)
        if region.type == RegionType.Dungeon:
            for location in region.locations:
                if key_checks and location not in self.found_locations:
                    if location.forced_item and 'Small Key' in location.item.name:
                        self.key_locations += 1
                    if location.name not in dungeon_events and '- Prize' not in location.name and location.name not in ['Agahnim 1', 'Agahnim 2']:
                        self.ttl_locations += 1
                if location not in self.found_locations:
                    self.found_locations.append(location)
                    if bk_relevant:
                        if self.big_key_special:
                            if special_big_key_found(self):
                                self.bk_found.add(location)
                                self.re_add_big_key_doors()
                        else:
                            self.bk_found.add(location)
                            self.re_add_big_key_doors()
                if location.name in dungeon_events and location.name not in self.events:
                    if self.flooded_key_check(location):
                        self.perform_event(location.name, key_region)
                if location.name in flooded_keys_reverse.keys() and self.location_found(
                        flooded_keys_reverse[location.name]):
                    self.perform_event(flooded_keys_reverse[location.name], key_region)

    def flooded_key_check(self, location):
        if location.name not in flooded_keys.keys():
            return True
        return flooded_keys[location.name] in [x.name for x in self.found_locations]

    def location_found(self, location_name):
        for l in self.found_locations:
            if l.name == location_name:
                return True
        return False

    def re_add_big_key_doors(self):
        self.big_key_opened = True
        queue = collections.deque(self.big_doors)
        while len(queue) > 0:
            exp_door = queue.popleft()
            self.avail_doors.append(exp_door)
            self.big_doors.remove(exp_door)

    def perform_event(self, location_name, key_region):
        self.events.add(location_name)
        queue = collections.deque(self.event_doors)
        while len(queue) > 0:
            exp_door = queue.popleft()
            if exp_door.door.req_event == location_name:
                self.avail_doors.append(exp_door)
                self.event_doors.remove(exp_door)
                if key_region is not None:
                    d_name = exp_door.door.name
                    if d_name not in self.door_krs.keys():
                        self.door_krs[d_name] = key_region

    def add_all_entrance_doors_check_unattached(self, region, world, player):
        door_list = [x for x in get_doors(world, region, player) if x.type in [DoorType.Normal, DoorType.SpiralStairs]]
        door_list.extend(get_entrance_doors(world, region, player))
        for door in door_list:
            if self.can_traverse(door):
                if door.dest is None and not self.in_door_list_ic(door, self.unattached_doors):
                    self.append_door_to_list(door, self.unattached_doors)
                elif door.req_event is not None and door.req_event not in self.events and not self.in_door_list(door,
                                                                                                                self.event_doors):
                    self.append_door_to_list(door, self.event_doors)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors)
        for entrance in region.entrances:
            door = world.check_for_door(entrance.name, player)
            if door is None:
                self.non_door_entrances.append(entrance)

    def add_all_doors_check_unattached(self, region, world, player):
        for door in get_doors(world, region, player):
            if self.can_traverse(door):
                if door.controller is not None:
                    door = door.controller
                if door.dest is None and not self.in_door_list_ic(door, self.unattached_doors):
                    self.append_door_to_list(door, self.unattached_doors)
                elif door.req_event is not None and door.req_event not in self.events and not self.in_door_list(door,
                                                                                                                self.event_doors):
                    self.append_door_to_list(door, self.event_doors)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors)

    def add_all_doors_check_proposed(self, region, proposed_map, valid_doors, flag, world, player, exception):
        for door in get_doors(world, region, player):
            key = proposal_key(door)
            if key in proposed_map and key.name in valid_doors:
                self.visited_doors.add(key)
            if door.blocked and exception(door):
                self.pinball_used = True
            if self.can_traverse(door, exception):
                if door.controller is not None:
                    door = door.controller
                if door.dest is None and door not in proposed_map.keys() and door.name in valid_doors:
                    if not self.in_door_list_ic(door, self.unattached_doors):
                        self.append_door_to_list(door, self.unattached_doors, flag)
                    else:
                        other = self.find_door_in_list(door, self.unattached_doors)
                        if self.crystal != other.crystal:
                            other.crystal = CrystalBarrier.Either
                elif door.req_event is not None and door.req_event not in self.events and not self.in_door_list(door,
                                                                                                                self.event_doors):
                    self.append_door_to_list(door, self.event_doors, flag)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors, flag)

    # same as above but traps are ignored, and flag is not used
    def add_all_doors_check_proposed_2(self, region, proposed_map, valid_doors, bk_relevant, world, player):
        for door in get_doors(world, region, player):
            key = proposal_key(door)
            if key in proposed_map and key.name in valid_doors:
                self.visited_doors.add(key)
            if self.can_traverse_ignore_traps(door):
                if door.controller is not None:
                    door = door.controller
                if door.dest is None and door not in proposed_map.keys() and door.name in valid_doors:
                    if not self.in_door_list_ic(door, self.unattached_doors):
                        self.append_door_to_list(door, self.unattached_doors)
                    else:
                        other = self.find_door_in_list(door, self.unattached_doors)
                        if self.crystal != other.crystal:
                            other.crystal = CrystalBarrier.Either
                elif (door.req_event is not None and door.req_event not in self.events
                      and not self.in_door_list(door, self.event_doors)):
                    self.append_door_to_list(door, self.event_doors)
                elif (bk_relevant and (door.bigKey or door.name in get_special_big_key_doors(world, player))
                      and not self.big_key_opened):
                    if not self.in_door_list(door, self.big_doors):
                        self.append_door_to_list(door, self.big_doors)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors)

    # same as above but traps are checked for
    def add_all_doors_check_proposed_3(self, region, proposed_map, valid_doors, bk_relevant, world, player):
        for door in get_doors(world, region, player):
            key = proposal_key(door)
            if key in proposed_map and key.name in valid_doors:
                self.visited_doors.add(key)
            if self.can_traverse(door):
                if door.controller is not None:
                    door = door.controller
                if door.dest is None and door not in proposed_map.keys() and door.name in valid_doors:
                    if not self.in_door_list_ic(door, self.unattached_doors):
                        self.append_door_to_list(door, self.unattached_doors)
                    else:
                        other = self.find_door_in_list(door, self.unattached_doors)
                        if self.crystal != other.crystal:
                            other.crystal = CrystalBarrier.Either
                elif (door.req_event is not None and door.req_event not in self.events
                      and not self.in_door_list(door, self.event_doors)):
                    self.append_door_to_list(door, self.event_doors)
                elif (bk_relevant and (door.bigKey or door.name in get_special_big_key_doors(world, player))
                      and not self.big_key_opened):
                    if not self.in_door_list(door, self.big_doors):
                        self.append_door_to_list(door, self.big_doors)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors)

    def add_all_doors_check_proposed_traps(self, region, proposed_traps, world, player):
        for door in get_doors(world, region, player):
            if self.can_traverse_ignore_traps(door) and door not in proposed_traps:
                if door.controller is not None:
                    door = door.controller
                if door.req_event is not None and door.req_event not in self.events and not self.in_door_list(door,
                                                                                                              self.event_doors):
                    self.append_door_to_list(door, self.event_doors, False)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors, False)

    def add_all_doors_check_key_region(self, region, key_region, world, player):
        for door in get_doors(world, region, player):
            if self.can_traverse(door):
                if door.req_event is not None and door.req_event not in self.events and not self.in_door_list(door,
                                                                                                              self.event_doors):
                    self.append_door_to_list(door, self.event_doors)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors)
                    if door.name not in self.door_krs.keys():
                        self.door_krs[door.name] = key_region
            else:
                if door.name not in self.door_krs.keys():
                    self.door_krs[door.name] = key_region

    def add_all_doors_check_keys(self, region, key_door_proposal, world, player):
        for door in get_doors(world, region, player):
            if self.can_traverse(door):
                if door.controller:
                    door = door.controller
                if door in key_door_proposal and door not in self.opened_doors:
                    if not self.in_door_list(door, self.small_doors):
                        self.append_door_to_list(door, self.small_doors)
                elif (door.bigKey or door.name in get_special_big_key_doors(world, player)) and not self.big_key_opened:
                    if not self.in_door_list(door, self.big_doors):
                        self.append_door_to_list(door, self.big_doors)
                elif door.req_event is not None and door.req_event not in self.events:
                    if not self.in_door_list(door, self.event_doors):
                        self.append_door_to_list(door, self.event_doors)
                elif not self.in_door_list(door, self.avail_doors):
                    self.append_door_to_list(door, self.avail_doors)

    def visited(self, region):
        if self.crystal == CrystalBarrier.Either:
            return region in self.visited_blue and region in self.visited_orange
        elif self.crystal == CrystalBarrier.Orange:
            return region in self.visited_orange
        elif self.crystal == CrystalBarrier.Blue:
            return region in self.visited_blue
        return False

    def visited_at_all(self, region):
        return region in self.visited_blue or region in self.visited_orange

    def found_forced_bk(self):
        for location in self.found_locations:
            if location.forced_big_key():
                return True
        return False

    def can_traverse(self, door, exception=None):
        if door.blocked:
            return exception(door) if exception else False
        if door.crystal not in [CrystalBarrier.Null, CrystalBarrier.Either]:
            return self.crystal == CrystalBarrier.Either or door.crystal == self.crystal
        return True

    def can_traverse_ignore_traps(self, door):
        if door.blocked and door.trapFlag == 0:
            return False
        if door.crystal not in [CrystalBarrier.Null, CrystalBarrier.Either]:
            return self.crystal == CrystalBarrier.Either or door.crystal == self.crystal
        return True

    def count_locations_exclude_specials(self, world, player):
        return count_locations_exclude_big_chest(self.found_locations, world, player)

    def validate(self, door, region, world, player):
        return self.can_traverse(door) and not self.visited(region) and valid_region_to_explore(region, self.dungeon,
                                                                                                world, player)

    def in_door_list(self, door, door_list):
        for d in door_list:
            if d.door == door and d.crystal == self.crystal:
                return True
        return False

    @staticmethod
    def in_door_list_ic(door, door_list):
        for d in door_list:
            if d.door == door:
                return True
        return False

    @staticmethod
    def find_door_in_list(door, door_list):
        for d in door_list:
            if d.door == door:
                return d
        return None

    def append_door_to_list(self, door, door_list, flag=False):
        if door.crystal == CrystalBarrier.Null:
            door_list.append(ExplorableDoor(door, self.crystal, flag))
        else:
            door_list.append(ExplorableDoor(door, door.crystal, flag))

    def key_door_sort(self, d):
        if d.door.smallKey:
            if d.door in self.opened_doors:
                return 1
            else:
                return 0
        return 2


def count_locations_exclude_big_chest(locations, world, player):
    cnt = 0
    for loc in locations:
        if ('- Big Chest' not in loc.name and not loc.forced_item and not reserved_location(loc, world, player)
                and not prize_or_event(loc) and not blind_boss_unavail(loc, locations, world, player)):
            cnt += 1
    return cnt


def prize_or_event(loc):
    return loc.name in dungeon_events or '- Prize' in loc.name or loc.name in ['Agahnim 1', 'Agahnim 2']


def reserved_location(loc, world, player):
    return hasattr(world, 'item_pool_config') and loc.name in world.item_pool_config.reserved_locations[player]


def blind_boss_unavail(loc, locations, world, player):
    if loc.name == "Thieves' Town - Boss":
        return (loc.parent_region.dungeon.boss.name == 'Blind' and
                (not any(x for x in locations if x.name == 'Suspicious Maiden') or
                 (world.get_region('Thieves Attic Window', player).dungeon.name == 'Thieves Town' and
                  not any(x for x in locations if x.name == 'Attic Cracked Floor'))))
    return False


class ExplorableDoor(object):

    def __init__(self, door, crystal, flag):
        self.door = door
        self.crystal = crystal
        self.flag = flag

    def __str__(self):
        return str(self.__unicode__())

    def __unicode__(self):
        return '%s (%s)' % (self.door.name, self.crystal.name)


def extend_reachable_state_improved(search_regions, state, proposed_map, all_regions, valid_doors, bk_flag, world, player, exception):
    local_state = state.copy()
    for region in search_regions:
        local_state.visit_region(region)
        local_state.add_all_doors_check_proposed(region, proposed_map, valid_doors, False, world, player, exception)
    while len(local_state.avail_doors) > 0:
        explorable_door = local_state.next_avail_door()
        if explorable_door.door.bigKey:
            if bk_flag:
                big_not_found = (not special_big_key_found(local_state) if local_state.big_key_special
                                 else local_state.count_locations_exclude_specials(world, player) == 0)
                if big_not_found:
                    continue  # we can't open this door
        connect_region = proposed_target(explorable_door.door, proposed_map, world, player)
        if connect_region is not None:
            if valid_region_to_explore_in_regions(connect_region, all_regions, world, player) and not local_state.visited(
                    connect_region):
                flag = explorable_door.flag or explorable_door.door.bigKey
                local_state.visit_region(connect_region, bk_flag=flag)
                local_state.add_all_doors_check_proposed(connect_region, proposed_map, valid_doors, flag, world, player, exception)
    return local_state


# bk_relevant means the big key doors need to be checks
def extend_reachable_state_lenient(search_regions, state, proposed_map, all_regions, valid_doors, bk_relevant,
                                   world, player, overworld=True):
    local_state = state.copy()
    for region in search_regions:
        local_state.visit_region(region, bk_relevant=bk_relevant)
        if world.trap_door_mode[player] == 'vanilla':
            local_state.add_all_doors_check_proposed_3(region, proposed_map, valid_doors, bk_relevant, world, player)
        else:
            local_state.add_all_doors_check_proposed_2(region, proposed_map, valid_doors, bk_relevant, world, player)
    while len(local_state.avail_doors) > 0:
        explorable_door = local_state.next_avail_door()
        if explorable_door.door.bigKey:
            if bk_relevant and (not special_big_key_found(local_state) if local_state.big_key_special
            else local_state.count_locations_exclude_specials(world, player) == 0):
                continue
        connect_region = proposed_target(explorable_door.door, proposed_map, world, player)
        if connect_region is not None:
            if (valid_region_to_explore_in_regions(connect_region, all_regions, world, player)
                    and (overworld or connect_region.type == RegionType.Dungeon
                         or escape_ledge(connect_region, world, player))
                    and not local_state.visited(connect_region)):
                local_state.visit_region(connect_region, bk_relevant=bk_relevant)
                if world.trap_door_mode[player] == 'vanilla':
                    local_state.add_all_doors_check_proposed_3(connect_region, proposed_map, valid_doors,
                                                               bk_relevant, world, player)
                else:
                    local_state.add_all_doors_check_proposed_2(connect_region, proposed_map, valid_doors,
                                                               bk_relevant, world, player)
    return local_state


def special_big_key_found(state):
    for location in state.found_locations:
        if location.forced_item and location.forced_item.bigkey:
            return True
    return False


def escape_ledge(region, world, player):
    """The ledge is safe during the escape only with vanilla entrances."""
    return (region.name == 'Hyrule Castle Ledge' and world.mode[player] == 'standard'
            and world.shuffle[player] == 'vanilla')


def valid_region_to_explore_in_regions(region, all_regions, world, player):
    if region is None:
        return False
    return ((region.type == RegionType.Dungeon and region in all_regions)
            or region.name in world.inaccessible_regions[player]
            or escape_ledge(region, world, player))


def valid_region_to_explore(region, name, world, player):
    if region is None:
        return False
    return ((region.type == RegionType.Dungeon and region.dungeon and region.dungeon.name in name)
            or region.name in world.inaccessible_regions[player]
            or escape_ledge(region, world, player))


def get_doors(world, region, player):
    res = []
    for ext in region.exits:
        door = world.check_for_door(ext.name, player)
        if door is not None:
            res.append(door)
    return res


def get_entrance_doors(world, region, player):
    res = []
    for ext in region.entrances:
        door = world.check_for_door(ext.name, player)
        if door is not None:
            res.append(door)
    return res
