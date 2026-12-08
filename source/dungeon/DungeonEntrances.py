import logging
from collections import Counter, defaultdict
from dataclasses import dataclass

import RaceRandom as random

from BaseClasses import Direction, DoorType, RegionType
from DungeonGenerator import dungeon_drops
from Dungeons import dungeon_regions
from source.dungeon.DropPortals import drop_portal_by_region, drop_portals
from source.dungeon.DungeonGenerationCommon import GenerationException, dungeon_portals

# the portal that never changes owner; standard also anchors Sanctuary to Hyrule Castle
ANCHORS = {
    'Hyrule Castle': 'Hyrule Castle South',
    'Eastern Palace': 'Eastern',
    'Desert Palace': 'Desert South',
    'Tower of Hera': 'Hera',
    'Agahnims Tower': 'Agahnims Tower',
    'Palace of Darkness': 'Palace of Darkness',
    'Swamp Palace': 'Swamp',
    'Skull Woods': 'Skull 3',
    'Thieves Town': 'Thieves Town',
    'Ice Palace': 'Ice',
    'Misery Mire': 'Mire',
    'Turtle Rock': 'Turtle Rock Main',
    'Ganons Tower': 'Ganons Tower',
}

vanilla_portal_owner = {portal: dungeon for dungeon, portals in dungeon_portals.items() for portal in portals}

# standard: the rain state blocks Hyrule Castle's exits other than these, and the ROM table holds ESCAPE_EXIT_LIMIT
ESCAPE_OPEN = ('Hyrule Castle South', 'Sanctuary')
ESCAPE_EXIT_LIMIT = 2


def door_pool_groups(world, player):
    """The dungeon groups of the door pool, derived without creating or changing world.dungeon_pool."""
    pool = world.dungeon_pool.get(player)
    if pool is not None:
        return [group for group, _ in pool]
    custom = world.customizer.get_custom_pools(player) if world.customizer else None
    if custom:
        return [list(group) for group in custom]
    # paired pairs up dungeons at random but always leaves groups of two or three
    if world.doorShuffle[player] in ('paired', 'partitioned', 'crossed'):
        return [[None, None]]
    return []


def free_active(world, player):
    """dungeon_entrances: free only allocates for a shuffled door pool of several dungeons and a shuffled overworld."""
    return (world.dungeon_entrances[player] == 'free'
            and world.dungeon_shuffle_algorithm[player] != 'classic'
            and world.shuffle[player] not in ('vanilla', 'swapped')
            and any(len(group) > 1 for group in door_pool_groups(world, player)))


def warn_inactive(world, player, mystery):
    if mystery or world.dungeon_entrances[player] != 'free':
        return
    if world.shuffle[player] == 'swapped':
        logging.getLogger('').warning('dungeon_entrances: free has no effect with swapped entrance shuffle')


def warn_ignored_pins(world, player):
    """Customizer entrance_owners only apply when free is active."""
    if free_active(world, player) or not world.customizer or not world.customizer.get_entrance_owners(player):
        return
    logging.getLogger('').warning('entrance_owners pins are ignored: dungeon_entrances: free is not active')


def anchors(world, player):
    result = {dungeon: [portal] for dungeon, portal in ANCHORS.items()}
    if world.mode[player] == 'standard':
        result['Hyrule Castle'].append('Sanctuary')
    return result


def portal_owner(world, player, portal):
    return world.entrance_owner[player].get(portal, vanilla_portal_owner[portal])


def splits_front_back(world, player, dungeon):
    """Whether door generation builds Skull Woods or Desert as unconnected Front and Back halves, as entrance shuffle
    assumes for their vanilla portals. With free, entrance shuffle treats a dungeon's portals as one connector in the
    per-portal modes, and in the cluster modes keeps that assumption only for a dungeon holding its vanilla portals."""
    if not free_active(world, player):
        return True
    return is_cluster_mode(world, player) and owned_portals(world, player, dungeon) == dungeon_portals[dungeon]


def drop_owner(world, player, drop_region):
    return world.entrance_owner[player].get(drop_region, drop_portal_by_region[drop_region].owner)


def owned_portals(world, player, dungeon):
    """Vanilla portals still owned, in dungeon_portals order, then acquired ones sorted."""
    kept = [p for p in dungeon_portals[dungeon] if portal_owner(world, player, p) == dungeon]
    acquired = sorted(p for p, owner in world.entrance_owner[player].items()
                      if owner == dungeon and p in vanilla_portal_owner and vanilla_portal_owner[p] != dungeon)
    return kept + acquired


def escape_exits(world, player):
    """The portals Hyrule Castle owns that the rain state blocks in standard."""
    return [p for p in owned_portals(world, player, 'Hyrule Castle') if p not in ESCAPE_OPEN]


def owned_drops(world, player, dungeon):
    """Vanilla drop portals still owned, in dungeon_drops order, then acquired ones sorted."""
    if dungeon not in dungeon_portals:
        raise KeyError(dungeon)
    kept = [d for d in dungeon_drops.get(dungeon, []) if drop_owner(world, player, d) == dungeon]
    acquired = sorted(d for d, owner in world.entrance_owner[player].items()
                      if owner == dungeon and d in drop_portal_by_region and drop_portal_by_region[d].owner != dungeon)
    return kept + acquired


def _pool_region_sets(world, player):
    """The region names of each door pool; until pairs are drawn, each dungeon stands for its own pool."""
    pool = world.dungeon_pool.get(player)
    if pool:
        return [set(regions) for _, regions in pool]
    custom = world.customizer.get_custom_pools(player) if world.customizer else None
    if custom:
        return [{r for d in group for r in dungeon_regions[d]} for group in custom]
    if world.doorShuffle[player] == 'crossed':
        return [{r for regions in dungeon_regions.values() for r in regions}]
    return [set(regions) for regions in dungeon_regions.values()]


def _kept_by_direction(setting, door):
    """Whether a door of a table shuffled per direction stays vanilla under setting (none/vertical/horizontal/both)."""
    return (setting == 'none'
            or (setting == 'vertical' and door.direction in [Direction.East, Direction.West])
            or (setting == 'horizontal' and door.direction in [Direction.North, Direction.South]))


def _vanilla_links(world, player, flags):
    """Pairs of region names door generation connects before it builds sectors, as handle_intensity_settings,
    connect_custom and customize_lobbies would for these flags."""
    from DoorShuffle import (logical_connections, interior_doors, default_door_connections,
                             default_one_way_connections, spiral_staircases, straight_staircases, open_edges, ladders,
                             falldown_pits, dungeon_warps, drop_falls)
    from source.dungeon.DungeonGenLocalSearch import drop_lobbies_locked  # both import this module

    def parent(entrance_name):
        return world.get_entrance(entrance_name, player).parent_region.name

    def portal_door(portal, door):
        return f'{portal.name} Portal', door.entrance.parent_region.name

    links = [(parent(e), r) for e, r in logical_connections]
    two_way = list(interior_doors)
    if flags.normal != 'both':
        two_way += [(a, b) for a, b in default_door_connections + default_one_way_connections
                    if _kept_by_direction(flags.normal, world.get_door(a, player))]
    if not flags.spiral:
        two_way += spiral_staircases
    if flags.edges != 'both':
        two_way += [(a, b) for a, b in open_edges if _kept_by_direction(flags.edges, world.get_door(a, player))]
    if not flags.straight:
        two_way += straight_staircases
    if not flags.ladder:
        two_way += ladders
    links += [(parent(a), parent(b)) for a, b in two_way]
    if not flags.lobbies:
        links += [portal_door(p, p.door) for p in world.dungeon_portals[player]]
    elif world.mode[player] == 'standard':
        sanctuary = world.get_portal('Sanctuary', player)
        links.append(portal_door(sanctuary, sanctuary.door))
    falls = []
    if flags.pit_warps not in ('pits', 'both'):
        falls += falldown_pits
    if flags.pit_warps not in ('warps', 'both'):
        falls += dungeon_warps
    if drop_lobbies_locked(flags):
        falls += drop_falls
    links += [(parent(e), r) for e, r in falls]
    links += [(d.entrance.parent_region.name, world.get_entrance(d.controller.name, player).parent_region.name)
              for d in world.doors if d.player == player and d.controller is not None]

    custom = world.customizer.get_doors() if world.customizer else None
    custom = (custom or {}).get(player) or {}
    for name, dest in (custom.get('doors') or {}).items():
        door = world.get_door(name, player)
        dest = dest if isinstance(dest, str) else dest.get('dest')
        if dest is None or door.type in [DoorType.Interior, DoorType.Logical]:
            continue
        if door.type in [DoorType.Hole, DoorType.Warp]:
            members = [d for d in world.doors if d.player == player and d.type in [DoorType.Hole, DoorType.Warp]
                       and d.group is not None and d.group == door.group] or [door]
            links += [(m.entrance.parent_region.name, parent(dest)) for m in members]
        else:
            links.append((parent(name), parent(dest)))
    for portal_name, door_name in (custom.get('lobbies') or {}).items():
        links.append(portal_door(world.get_portal(portal_name, player), world.get_door(door_name, player)))
    return links


def bound_groups(world, player, flags):
    """Groups of two or more portal names and Drop Portal regions whose doors share a sector at these flags: the
    sectors convert_to_sectors would build, found without connecting anything."""
    pools = _pool_region_sets(world, player)
    root = {}

    def find(r):
        while root.get(r, r) != r:
            root[r] = root.get(root[r], root[r])
            r = root[r]
        return r

    for a, b in _vanilla_links(world, player, flags):
        if any(a in pool and b in pool for pool in pools):
            root[find(a)] = find(b)

    members = {f'{p.name} Portal': p.name for p in world.dungeon_portals[player]}
    members.update({d: d for d in drop_portal_by_region})
    grouped = {}
    for region, name in members.items():
        grouped.setdefault(find(region), set()).add(name)
    return sorted((frozenset(g) for g in grouped.values() if len(g) > 1), key=sorted)


@dataclass(frozen=True)
class EntranceUnit:
    """Portals and drop portals that must share an owner. fixed_world: the world entrance shuffle leaves the unit's
    entrances in; spot: the cluster spot whose holes these are; bound_to_anchor: the dungeon whose anchor shares a
    sector with the unit, which fixes its owner; hole_spot: entrance shuffle places the unit at a leftover hole spot
    (a linked pair, or an independent drop) in its owner's world."""
    portals: tuple[str, ...]
    drops: tuple[str, ...]
    fixed_world: RegionType | None
    spot: str | None
    bound_to_anchor: str | None = None
    hole_spot: bool = False


SPOT_SIZES = {**{dungeon: 1 for dungeon in ANCHORS},
              'Hyrule Castle': 3, 'Agahnims Tower': 1, 'Desert Palace': 4, 'Turtle Rock': 4, 'Skull Woods': 4}

SKULL_DOORS = ['Skull 1', 'Skull 2 East', 'Skull 2 West']
SKULL_DROPS = [p.region for p in drop_portals if p.owner == 'Skull Woods']


def _mode_config(world, player):
    from source.overworld.EntranceShuffle2 import modes
    return modes.get(world.shuffle[player])


def is_cluster_mode(world, player):
    cfg = _mode_config(world, player) or {}
    return any(pool.get('special') == 'fixed_shuffle' for pool in cfg.get('pools', {}).values())


def _flatten(entries):
    for entry in entries:
        if isinstance(entry, str):
            yield entry
        else:
            yield from _flatten(entry)


def _treatment(world, player, cfg, keep_together, entrance):
    """How entrance shuffle handles an overworld entrance or hole, as link_entrances_new runs its pools:
    'fixed' stays in place, 'forest' shuffles among the Skull Woods forest slots, 'pool' moves with a pool,
    'leftover' moves with the leftover shuffle, which links holes to their exits."""
    if cfg is None:
        return 'fixed'
    skull_woods = world.skullwoods[player]
    for pool in cfg.get('pools', {}).values():
        if entrance not in _flatten(pool.get('entrances', []) + pool.get('connectors', [])):
            continue
        special = pool.get('special')
        if special == 'drops':  # handle_skull_woods_drops
            if skull_woods in ('restricted', 'loose'):
                return 'fixed'
            if skull_woods == 'original':
                return 'forest'
            if keep_together and entrance in ('Skull Woods First Section Hole (East)',
                                              'Skull Woods First Section Hole (West)'):
                return 'fixed'
        elif special == 'skull':  # handle_skull_woods_entrances
            if skull_woods in ('restricted', 'original'):
                return 'forest'
        elif special == 'vanilla':  # no dungeon entrance sits in a conditional vanilla pool
            return 'fixed'
        else:
            return 'pool'
    return 'fixed' if cfg['undefined'] == 'vanilla' else 'leftover'


def _keep_drops_together(world, player, cfg):
    keep_together = (cfg or {}).get('keep_drops_together', 'on') == 'on'
    if world.linked_drops[player] != 'unset':
        keep_together = world.linked_drops[player] == 'linked'
    return keep_together


def _overworld_entrances(world, player):
    """Portal name or Drop Portal region -> the overworld entrance or hole it sits at before entrance shuffle.
    Inverted swaps the Agahnims Tower and Ganons Tower exits."""
    from DoorShuffle import portal_map
    from source.overworld.EntranceShuffle2 import drop_map

    swap = {'Agahnims Tower': 'Ganons Tower', 'Ganons Tower': 'Agahnims Tower'} if world.is_atgt_swapped(player) else {}
    result = {p: swap.get(portal_map[p][0], portal_map[p][0]) for p in vanilla_portal_owner}
    result.update({region: hole for hole, region in drop_map.items() if region in drop_portal_by_region})
    return result


def _treatments(world, player, ow_entrance):
    cfg = _mode_config(world, player)
    keep_together = _keep_drops_together(world, player, cfg)
    return {name: _treatment(world, player, cfg, keep_together, e) for name, e in ow_entrance.items()}


def _drop_spots(world, player, cfg, keep_together):
    """world -> the spots the leftover shuffle may give a dungeon drop there: holes, or with linked drops linked hole
    and entrance pairs. None when cross_world is on."""
    from source.overworld.EntranceShuffle2 import drop_map, linked_drop_map
    if cfg.get('cross_world', 'off') == 'on':
        return None
    inverted = world.mode[player] == 'inverted'
    fixed = set()
    if not world.shuffle_ganon[player]:
        fixed.add('Inverted Pyramid Hole' if inverted else 'Pyramid Hole')
    if world.mode[player] == 'standard':
        fixed.add('Hyrule Castle Secret Entrance Drop')
    if is_cluster_mode(world, player):  # the forest holes go with the Skull Woods spot
        fixed.update(hole for hole, region in drop_map.items() if region in SKULL_DROPS)
    spots = Counter()
    for hole in drop_map:
        if hole in fixed or hole.startswith('Inverted') != inverted and 'Pyramid' in hole:
            continue
        if keep_together and hole not in linked_drop_map:
            continue
        spot = (hole, linked_drop_map[hole]) if keep_together else (hole,)
        if all(_treatment(world, player, cfg, keep_together, e) == 'leftover' for e in spot):
            spots[world.get_entrance(spot[-1], player).parent_region.type] += 1
    return spots


def _drop_spot_world(world, player, cfg, keep_together):
    """The one world holding every spot the leftover shuffle may give a dungeon drop, or None when both worlds hold
    some or cross_world is on."""
    spots = _drop_spots(world, player, cfg, keep_together)
    return next(iter(spots)) if spots is not None and len(spots) == 1 else None


def hole_spot_worlds(world, player):
    """Drop Portal region -> its world, for drops the leftover shuffle places when all its hole spots lie in one
    world."""
    cfg = _mode_config(world, player)
    keep_together = _keep_drops_together(world, player, cfg)
    spot_world = _drop_spot_world(world, player, cfg, keep_together)
    if spot_world is None:
        return {}
    treat = _treatments(world, player, _overworld_entrances(world, player))
    skip = set(SKULL_DROPS) if is_cluster_mode(world, player) else set()
    return {d: spot_world for d in drop_portal_by_region if treat[d] == 'leftover' and d not in skip}


def entrance_units(world, player, flags):
    """The flexible units: every non-anchor portal and every drop portal, grouped by the entrance shuffle settings
    and the sectors they share at these flags."""
    from source.overworld.EntranceShuffle2 import drop_map, linked_drop_map

    cfg = _mode_config(world, player)
    keep_together = _keep_drops_together(world, player, cfg)
    cluster = is_cluster_mode(world, player)
    skull_pools = cfg is not None and any(pool.get('special') in ('skull', 'drops')
                                          for pool in cfg.get('pools', {}).values())

    anchor_of = {p: d for d, ps in anchors(world, player).items() for p in ps}
    ow_entrance = _overworld_entrances(world, player)
    portal_at = {e: p for p, e in ow_entrance.items() if p in vanilla_portal_owner}
    treat = _treatments(world, player, ow_entrance)

    root = {}

    def find(n):
        while root.get(n, n) != n:
            n = root[n]
        return n

    def union(names):
        names = list(names)
        for n in names[1:]:
            root[find(n)] = find(names[0])

    attached = {}  # pieces the settings give to an anchor's dungeon, owned through that anchor
    bound = {}  # pieces sharing a sector with an anchor
    spot = {}
    spotted = set()  # pieces entrance shuffle places at a leftover hole spot: linked portals, or independent drops

    if keep_together:
        for hole, linked in linked_drop_map.items():
            drop, portal = drop_map[hole], portal_at.get(linked)
            if drop in drop_portal_by_region and portal and treat[drop] == treat[portal] == 'leftover':
                if portal in anchor_of:
                    attached[drop] = anchor_of[portal]
                else:
                    union([portal, drop])
                    spotted.add(portal)
    else:
        spotted.update(d for d in drop_portal_by_region
                       if treat[d] == 'leftover' and not (cluster and d in SKULL_DROPS))
    spot_world = _drop_spot_world(world, player, cfg, keep_together) if spotted else None
    if cluster:
        union(SKULL_DROPS)
        spot.update({d: 'Skull Woods' for d in SKULL_DROPS})
    elif skull_pools and world.skullwoods[player] == 'restricted':
        attached.update({n: 'Skull Woods' for n in SKULL_DOORS + SKULL_DROPS})
    elif skull_pools and world.skullwoods[player] == 'original':
        union(SKULL_DOORS + SKULL_DROPS)

    for group in bound_groups(world, player, flags):
        union(n for n in group if n not in anchor_of)
        bound.update({n: anchor_of[a] for a in group if a in anchor_of for n in group})

    members = {}
    for name in ow_entrance:
        if name not in anchor_of:
            members.setdefault(find(name), []).append(name)
    units = []
    for names in members.values():
        owners = {attached.get(n) or bound.get(n) for n in names} - {None}
        if len(owners) > 1:
            raise ValueError(f'{sorted(names)} share a unit with the anchors of {sorted(owners)}')
        names = [n for n in names if n not in attached]
        if not names:
            continue
        worlds = {world.get_entrance(ow_entrance[n], player).parent_region.type
                  for n in names if treat[n] in ('fixed', 'forest')}
        if cluster and spot.keys() & set(names):  # the Skull Woods spot's holes, whatever the skullwoods option
            worlds = {world.get_entrance(ow_entrance[ANCHORS['Skull Woods']], player).parent_region.type}
        elif not worlds and spot_world is not None and spotted.intersection(names):
            worlds = {spot_world}
        units.append(EntranceUnit(
            portals=tuple(sorted(n for n in names if n in vanilla_portal_owner)),
            drops=tuple(sorted(n for n in names if n in drop_portal_by_region)),
            fixed_world=worlds.pop() if len(worlds) == 1 else None,
            spot=next((spot[n] for n in names if n in spot), None),
            bound_to_anchor=owners.pop() if owners else None,
            hole_spot=not cluster and bool(spotted.intersection(names))))
    return sorted(units, key=lambda u: (u.portals, u.drops))


def _escape_exit(name):
    return name in vanilla_portal_owner and name not in ESCAPE_OPEN


class OwnerAllocationError(GenerationException):
    pass


# lite keeps these dungeons in one world; the world comes from the world state, so inverted swaps AT and GT
LITE_PROMISES = {
    'Hyrule Castle': RegionType.LightWorld,
    'Eastern Palace': RegionType.LightWorld,
    'Desert Palace': RegionType.LightWorld,
    'Tower of Hera': RegionType.LightWorld,
    'Agahnims Tower': RegionType.LightWorld,
    'Ice Palace': RegionType.DarkWorld,
    'Misery Mire': RegionType.DarkWorld,
    'Turtle Rock': RegionType.DarkWorld,
    'Ganons Tower': RegionType.DarkWorld,
}


def lite_promised_world(world, player, dungeon):
    """The world lite promises this dungeon: the world of its anchor's vanilla entrance. None outside lite and for
    dungeons lite makes no promise about."""
    if world.shuffle[player] != 'lite' or dungeon not in LITE_PROMISES:
        return None
    entrance = _overworld_entrances(world, player)[ANCHORS[dungeon]]
    return world.get_entrance(entrance, player).parent_region.type


def _vanilla_owner(name):
    return vanilla_portal_owner[name] if name in vanilla_portal_owner else drop_portal_by_region[name].owner


def _label(unit):
    return ', '.join(unit.portals + unit.drops)


def _spot_weight(names):
    """Spot entrances among these pieces: portals other than Sanctuary, whose graveyard is not a spot."""
    return sum(1 for n in names if n in vanilla_portal_owner and n != 'Sanctuary')


# search steps before allocation gives up; a feasible allocation takes about one step per unit and dungeon
SEARCH_BUDGET = 5000


class _Budget:
    def __init__(self):
        self.limit = self.left = SEARCH_BUDGET

    def spend(self):
        self.left -= 1
        if self.left < 0:
            raise OwnerAllocationError(f'Owner allocation gave up after {self.limit} search steps')


def _backtrack(count, options, apply, undo, budget, blocked=None):
    """Depth-first search for one choice per level 0..count-1. options(i): the choices for level i under the
    earlier ones, tried last first; apply(i, c) and undo(i, c) update the state; blocked(i): a level >= i left
    with no choice, which cuts the branch, or None. Returns (choices or None, the level that stopped the search
    furthest in)."""
    if count == 0:
        return [], None
    levels, chosen = [options(0)], []
    stuck, furthest = None, -1
    while levels:
        depth = len(levels) - 1
        if len(chosen) > depth:
            undo(depth, chosen.pop())
        if not levels[-1]:
            if depth > furthest:
                stuck, furthest = depth, depth
            levels.pop()
            continue
        budget.spend()
        choice = levels[-1].pop()
        apply(depth, choice)
        chosen.append(choice)
        if len(chosen) == count:
            return chosen, None
        stop = blocked(len(chosen)) if blocked else None
        if stop is None:
            levels.append(options(len(chosen)))
        elif len(chosen) > furthest:
            stuck, furthest = stop, len(chosen)
    return None, stuck


class _Allocation:
    """State shared by both allocation paths: door pools, pins, the worlds of fixed-location units,
    and the spot entrances each dungeon owns so far."""

    def __init__(self, world, player, units):
        pool = world.dungeon_pool.get(player)
        if not pool:
            raise OwnerAllocationError(f'Owner allocation needs world.dungeon_pool for player {player}')
        self.world, self.player, self.units = world, player, units
        self.groups = [sorted(group) for group, _ in pool]
        self.cluster = is_cluster_mode(world, player)
        cfg = _mode_config(world, player) or {}
        # a dungeon in a cluster mode sits on one spot, so it lies in one world whatever cross_world says
        self.same_world = self.cluster or cfg.get('cross_world', 'off') != 'on'
        self.promise = {d: lite_promised_world(world, player, d) for d in ANCHORS}
        self.pins = customizer_pins(world, player)
        if self.cluster and world.mode[player] == 'standard':
            self.forced = {'Hyrule Castle West': 'Hyrule Castle', 'Hyrule Castle East': 'Hyrule Castle'}
        else:
            self.forced = {}
        self.ow_entrance = _overworld_entrances(world, player)
        self.treat = _treatments(world, player, self.ow_entrance)
        self.budget = _Budget()

        self.fixed = defaultdict(Counter)  # dungeon -> world -> fixed-location pieces it owns
        self.owned = Counter()  # dungeon -> spot entrances it owns
        self.size = {}  # cluster modes: dungeon -> the size of the spot it will take
        # per-portal modes with cross_world off: world -> hole spots, and dungeon -> units it owns that need one
        self.hole_spots = None
        if self.same_world and not self.cluster:
            self.hole_spots = _drop_spots(world, player, cfg, _keep_drops_together(world, player, cfg))
        self.spot_units = Counter()
        self.escape_limit = world.mode[player] == 'standard'
        self.escape_exits = 0  # standard: portals Hyrule Castle owns besides ESCAPE_OPEN
        # standard keeps Hyrule Castle in the light world; otherwise its world follows what it owns
        if self.same_world and world.mode[player] == 'standard':
            self.fixed['Hyrule Castle'][RegionType.LightWorld] += 1
        # with Ganon unshuffled entrance shuffle leaves Ganons Tower on its entrance (cluster modes count it per spot)
        if self.same_world and not self.cluster and not world.shuffle_ganon[player]:
            self.fixed['Ganons Tower'][self._world_at(ANCHORS['Ganons Tower'])] += 1

        # pieces outside the units keep their anchor's or vanilla dungeon
        in_units = {n for u in units for n in u.portals + u.drops}
        anchor_of = {p: d for d, ps in anchors(world, player).items() for p in ps}
        self.result = {}
        for name in self.ow_entrance:
            if name in in_units:
                continue
            owner = anchor_of.get(name) or _vanilla_owner(name)
            if name in self.pins:
                if self.pins[name] != owner:
                    raise OwnerAllocationError(f'{name} always belongs to {owner}; '
                                               f'it cannot be pinned to {self.pins[name]}')
                self.result[name] = owner
            if self._located(name):
                self.fixed[owner][self._world_at(name)] += 1
            if self.hole_spots is not None and name in drop_portal_by_region and self.treat[name] == 'leftover':
                self.spot_units[owner] += 1  # a linked drop attached to its anchor's dungeon
            self.owned[owner] += _spot_weight([name])
            if owner == 'Hyrule Castle' and _escape_exit(name):
                self.escape_exits += 1

        self.unit_group = {unit: self._group_of(unit) for unit in units}
        self.where = {unit: self._where(unit) for unit in units}
        self.weight = {unit: _spot_weight(unit.portals + unit.drops) for unit in units}

    def _world_at(self, name):
        return self.world.get_entrance(self.ow_entrance[name], self.player).parent_region.type

    def _located(self, name):
        """Whether entrance shuffle leaves this piece where it is. In cluster modes spot entrances follow their
        owner's spot."""
        if self.treat[name] not in ('fixed', 'forest'):
            return False
        return not (self.cluster and _spot_weight([name]))

    def _group_of(self, unit):
        found = {i for n in unit.portals + unit.drops for i, g in enumerate(self.groups) if _vanilla_owner(n) in g}
        if len(found) != 1:
            raise OwnerAllocationError(f'{_label(unit)} does not lie in exactly one door pool')
        return self.groups[found.pop()]

    def _where(self, unit):
        """The world a unit's owner must keep, or None."""
        names = unit.portals + unit.drops
        if self.same_world and len({self._world_at(n) for n in names if self._located(n)}) > 1:
            raise OwnerAllocationError(f'{_label(unit)} stay in both worlds; no owner keeps them in one')
        if self.cluster and all(_spot_weight([n]) for n in names):
            return None
        return unit.fixed_world

    def worlds(self, dungeon):
        return {w for w, c in self.fixed[dungeon].items() if c}

    def refusal(self, unit, dungeon):
        """Why dungeon may not own unit now, or None."""
        if dungeon not in self.unit_group[unit]:
            return 'outside its door pool'
        where = self.where[unit]
        if where is not None:
            if self.same_world and self.worlds(dungeon) - {where}:
                return f'it already owns a fixed entrance outside the {where.name}'
            if self.promise[dungeon] not in (None, where):
                return f'lite keeps it in the {self.promise[dungeon].name}'
        if self.hole_spots is not None:
            known = self.known_world(dungeon, where)
            if known is not None and self.spot_demand(known, dungeon, unit.hole_spot) > self.hole_spots[known]:
                return f'the {known.name} has no hole spot left for it'
        if self.escape_limit and dungeon == 'Hyrule Castle':
            if self.escape_exits + sum(map(_escape_exit, unit.portals)) > ESCAPE_EXIT_LIMIT:
                return f'standard allows Hyrule Castle {ESCAPE_EXIT_LIMIT} entrances besides {" and ".join(ESCAPE_OPEN)}'
        return self.spot_refusal(unit, dungeon)

    def known_world(self, dungeon, where=None):
        """The one world dungeon's fixed entrances, lite promise and where already decide, or None."""
        found = self.worlds(dungeon) | ({where} if where else set()) | ({self.promise[dungeon]} - {None})
        return next(iter(found)) if len(found) == 1 else None

    def spot_demand(self, world, dungeon, gain):
        """Hole spots in world the dungeons bound there need, with dungeon bound there and owning gain more."""
        others = sum(c for d, c in self.spot_units.items() if d != dungeon and self.known_world(d) == world)
        return others + self.spot_units[dungeon] + gain

    def spot_refusal(self, unit, dungeon):
        return None

    def take(self, unit, dungeon, sign):
        if self.where[unit] is not None:
            self.fixed[dungeon][self.where[unit]] += sign
        self.spot_units[dungeon] += sign * unit.hole_spot
        self.owned[dungeon] += sign * self.weight[unit]
        if dungeon == 'Hyrule Castle':
            self.escape_exits += sign * sum(map(_escape_exit, unit.portals))

    def pinned_owner(self, unit):
        """The owner pins, sector binding or standard give the unit, or None."""
        names = unit.portals + unit.drops
        pinned = {self.pins[n] for n in names if n in self.pins}
        if len(pinned) > 1:
            raise OwnerAllocationError(f'{_label(unit)} share an owner but are pinned to {sorted(pinned)}')
        for name in names:
            if name in self.forced:
                if pinned - {self.forced[name]}:
                    raise OwnerAllocationError(f'standard keeps {name} with {self.forced[name]}; '
                                               f'it cannot be pinned to {pinned.pop()}')
                pinned = {self.forced[name]}
        if unit.bound_to_anchor is not None:
            if pinned - {unit.bound_to_anchor}:
                raise OwnerAllocationError(f'{_label(unit)} share a sector with the {unit.bound_to_anchor} anchor; '
                                           f'they cannot be pinned to {pinned.pop()}')
            pinned = {unit.bound_to_anchor}
        return pinned.pop() if pinned else None

    def place_pinned(self, units):
        """Gives each pinned unit its owner; returns the rest."""
        free = []
        for unit in units:
            owner = self.pinned_owner(unit)
            if owner is None:
                free.append(unit)
                continue
            why = self.refusal(unit, owner)
            if why:
                raise OwnerAllocationError(f'{_label(unit)} cannot belong to {owner}: {why}')
            self.take(unit, owner, 1)
            self.result.update({n: owner for n in unit.portals + unit.drops})
        return free

    def candidates(self, unit):
        options = [d for d in self.unit_group[unit] if self.refusal(unit, d) is None]
        random.shuffle(options)
        return options

    def placeable(self, unit):
        return any(self.refusal(unit, d) is None for d in self.unit_group[unit])

    def first_blocked(self, free, start):
        """The index of the first unit from start on that no dungeon may own now, or None."""
        return next((i for i in range(start, len(free)) if not self.placeable(free[i])), None)

    def record(self, free, chosen):
        for unit, dungeon in zip(free, chosen):
            self.result.update({n: dungeon for n in unit.portals + unit.drops})
        return self.result

    def assign(self):
        """Pins and sector-bound units first, then the rest in random order, each taking a random dungeon of its
        door pool that keeps fixed-location units in one world (cross_world off) and the lite promises."""
        free = self.place_pinned(self.units)
        random.shuffle(free)

        def blocked(i):
            return self.first_blocked(free, i)

        chosen, stuck = _backtrack(len(free), lambda i: self.candidates(free[i]),
                                   lambda i, d: self.take(free[i], d, 1), lambda i, d: self.take(free[i], d, -1),
                                   self.budget, blocked)
        if chosen is None:
            raise OwnerAllocationError(f'No owner fits {_label(free[stuck])} together with the other units')
        return self.record(free, chosen)


class _ClusterAllocation(_Allocation):
    """Cluster modes: each dungeon takes a spot size, then owns exactly that many spot entrances (its anchor
    included). The dungeon on the Skull Woods spot owns the spot's holes."""

    def __init__(self, world, player, units):
        super().__init__(world, player, units)
        self.pool_of = {d: i for i, g in enumerate(self.groups) for d in g}
        self.spot_world = {d: self._world_at(ANCHORS[d]) for d in ANCHORS}
        self.sizes_left = [Counter(SPOT_SIZES[d] for d in g) for g in self.groups]
        # the Skull Woods spot goes to its occupant, so other dungeons match only the other spots
        self.supply = [Counter((SPOT_SIZES[d], self.spot_world[d]) for d in g if d != 'Skull Woods')
                       for g in self.groups]
        self.occupant = None
        if not world.shuffle_ganon[player]:  # entrance shuffle leaves Ganons Tower on its own spot
            self.fixed['Ganons Tower'][self.spot_world['Ganons Tower']] += 1

    def demand(self, pool, size, where):
        return sum(1 for d in self.groups[pool]
                   if d != self.occupant and self.size.get(d) == size and where in self.worlds(d))

    def size_refusal(self, dungeon, size):
        if self.owned[dungeon] > size:
            return f'it owns {self.owned[dungeon]} spot entrances'
        pool = self.pool_of[dungeon]
        for where in self.worlds(dungeon):
            if dungeon != self.occupant and self.demand(pool, size, where) >= self.supply[pool][(size, where)]:
                return f'no {where.name} spot of size {size} is left'
        return None

    def spot_refusal(self, unit, dungeon):
        size = self.size.get(dungeon)
        if size is None:  # pins come before sizes; sizes then respect them
            return None
        if self.owned[dungeon] + self.weight[unit] > size:
            return f'its spot of size {size} is full'
        where, pool = self.where[unit], self.pool_of[dungeon]
        if (where is not None and dungeon != self.occupant and where not in self.worlds(dungeon)
                and self.demand(pool, size, where) >= self.supply[pool][(size, where)]):
            return f'no {where.name} spot of size {size} is left'
        return None

    def set_size(self, dungeon, size, sign):
        pool = self.sizes_left[self.pool_of[dungeon]]
        pool[size] -= sign
        if sign > 0:
            self.size[dungeon] = size
        else:
            del self.size[dungeon]

    def sizes_fit(self):
        """Whether each pool's sizes left can still cover the spot entrances its unsized dungeons own."""
        for pool, group in enumerate(self.groups):
            owned = sorted((self.owned[d] for d in group if d not in self.size), reverse=True)
            left = sorted(self.sizes_left[pool].elements(), reverse=True)
            if any(o > s for o, s in zip(owned, left)):
                return False
        return True

    def assign(self):
        spot_unit = next((u for u in self.units if u.spot == 'Skull Woods'), None)
        if self.world.mode[self.player] == 'standard':
            self.set_size('Hyrule Castle', SPOT_SIZES['Hyrule Castle'], 1)
        if not self.world.shuffle_ganon[self.player]:
            self.set_size('Ganons Tower', SPOT_SIZES['Ganons Tower'], 1)
        free = self.place_pinned([u for u in self.units if u is not spot_unit])
        open_units = free + ([spot_unit] if spot_unit else [])
        for group in self.groups:
            entrances = (sum(self.owned[d] for d in group)
                         + sum(self.weight[u] for u in open_units if self.unit_group[u] is group))
            if entrances != sum(SPOT_SIZES[d] for d in group):
                raise OwnerAllocationError(f'The door pool {group} has {entrances} spot entrances for spots of '
                                           f'{sum(SPOT_SIZES[d] for d in group)}')
        random.shuffle(free)
        order = sorted(ANCHORS)
        random.shuffle(order)
        skull = SPOT_SIZES['Skull Woods']
        first_unit = 1 + len(order)

        def occupants():
            if spot_unit is None:  # the holes keep their vanilla owner
                options = ['Skull Woods']
            else:
                pinned = self.pinned_owner(spot_unit)
                options = [pinned] if pinned else list(self.unit_group[spot_unit])
                options = [d for d in options if self.refusal(spot_unit, d) is None]
            options = [d for d in options if d not in self.size and self.sizes_left[self.pool_of[d]][skull]
                       and self.owned[d] + (self.weight[spot_unit] if spot_unit else 0) <= skull]
            random.shuffle(options)
            return options

        def sizes(dungeon):
            if dungeon in self.size:
                return [None]
            left = list(self.sizes_left[self.pool_of[dungeon]].elements())
            random.shuffle(left)  # first appearance weights each size by its spots
            options = [s for s in dict.fromkeys(left) if self.size_refusal(dungeon, s) is None]
            return options[::-1]

        def options(i):
            if i == 0:
                return occupants()
            if i < first_unit:
                return sizes(order[i - 1])
            return self.candidates(free[i - first_unit])

        def apply(i, choice, sign=1):
            if i == 0:
                self.set_size(choice, skull, sign)
                if spot_unit is not None:
                    self.take(spot_unit, choice, sign)
                self.occupant = choice if sign > 0 else None
            elif i < first_unit:
                if choice is not None:
                    self.set_size(order[i - 1], choice, sign)
            else:
                self.take(free[i - first_unit], choice, sign)

        def blocked(i):
            if i < first_unit:
                return None if self.sizes_fit() else i
            found = self.first_blocked(free, i - first_unit)
            return None if found is None else found + first_unit

        chosen, stuck = _backtrack(first_unit + len(free), options, apply, lambda i, c: apply(i, c, -1),
                                   self.budget, blocked)
        if chosen is None:
            if stuck == 0:
                raise OwnerAllocationError('No dungeon can take the Skull Woods spot')
            if stuck < first_unit:
                raise OwnerAllocationError(f'No spot size fits {order[stuck - 1]}')
            raise OwnerAllocationError(f'No owner fits {_label(free[stuck - first_unit])} together with the other '
                                       f'units')
        if spot_unit is not None:
            self.result.update({n: chosen[0] for n in spot_unit.portals + spot_unit.drops})
        self.world.dungeon_spot_size[self.player] = dict(self.size)
        self.world.spot_occupant[self.player] = {'Skull Woods': chosen[0]}
        return self.record(free, chosen[first_unit:])


def customizer_pins(world, player):
    owners = world.customizer.get_entrance_owners(player) if world.customizer else None
    return dict(owners or {})


def assign_owners(world, player, units):
    """Owners for every member of the units. Per-portal modes give each unit a dungeon of its door pool; cluster
    modes also give each dungeon a spot size (world.dungeon_spot_size) and the Skull Woods spot an occupant
    (world.spot_occupant). Backtracks when a choice leaves something without an owner."""
    allocation = _ClusterAllocation if is_cluster_mode(world, player) else _Allocation
    return allocation(world, player, units).assign()


def allocate_entrance_owners(world, player):
    """Owners for this player's units, stored in world.entrance_owner; creates the door pool they come from."""
    from DoorShuffle import create_dungeon_pool
    from source.dungeon.DungeonGenLocalSearch import DoorFlags
    if not world.dungeon_pool.get(player):
        create_dungeon_pool(world, player)
    units = entrance_units(world, player, DoorFlags.for_player(world, player))
    world.entrance_owner[player] = assign_owners(world, player, units)
    for portal in world.dungeon_portals[player]:
        owner = portal_owner(world, player, portal.name)
        moved = owner != vanilla_portal_owner[portal.name]
        portal.change_dungeon(world.get_dungeon(owner, player).dungeon_id if moved else None)
