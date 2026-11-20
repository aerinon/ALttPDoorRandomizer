from contextlib import contextmanager

from BaseClasses import CollectionState
from Items import ItemFactory, item_table

# what the escape may need; progressive items twice where a second level opens more
ESCAPE_CANDIDATES = ['Progressive Sword', 'Progressive Sword', 'Progressive Bow', 'Progressive Bow',
                     'Progressive Glove', 'Progressive Glove', 'Book of Mudora', 'Hammer', 'Hookshot', 'Magic Mirror',
                     'Ocarina', 'Pegasus Boots', 'Cape', 'Mushroom', 'Shovel', 'Lamp', 'Magic Powder', 'Moon Pearl',
                     'Cane of Somaria', 'Cane of Byrna', 'Fire Rod', 'Ice Rod', 'Flippers', 'Bombos', 'Ether', 'Quake',
                     'Bottle', 'Blue Boomerang', 'Red Boomerang']


SWORDS = ['Progressive Sword', 'Fighter Sword', 'Master Sword', 'Tempered Sword', 'Golden Sword']
BOWS = ['Progressive Bow', 'Bow']


def escape_name(item):
    """The name escape_needs uses for an item: progressive for any sword or bow."""
    return 'Progressive Sword' if item in SWORDS else 'Progressive Bow' if item in BOWS else item


def uncle_weapons(world, player):
    """The escape items Link's Uncle may hold, as generate_itempool chooses its escape weapon: the customizer's
    choice if it places one, else a sword (not swordless), a bow (not retro; neither with vanilla_fill), Hammer, Fire
    Rod, Cane of Somaria or Cane of Byrna. None when Link starts with a weapon (Uncle gives none)."""
    if world.state.has_blunt_weapon(player):
        return None
    placements = world.customizer.get_placements() if world.customizer else None
    custom = placements.get(player, {}).get("Link's Uncle") if placements else None
    if custom:
        return [escape_name(custom)]
    weapons = [] if world.swords[player] == 'swordless' else ['Progressive Sword']
    if world.algorithm != 'vanilla_fill':
        weapons += [] if world.bow_mode[player].startswith('retro') else ['Progressive Bow']
        weapons += ['Hammer', 'Fire Rod', 'Cane of Somaria', 'Cane of Byrna']
    return weapons


def uncle_pool_item(name, pool):
    """The pool item generate_itempool gives Link's Uncle for the escape item name (escape_name), or None."""
    return next((item for item in pool if escape_name(item) == name), None)


class EscapeNeeds(object):
    def __init__(self, items, reach):
        self.items = items  # names of the items the escape needs before Zelda is delivered, in gate order
        self.count = len(items)
        self.reach = reach  # reach[k]: locations reachable with the first k of them (and every key)


@contextmanager
def finished_world(world, player):
    """While key doors are chosen, the world as set_rules expects it, undone on exit: rules (Rules.rules_sandbox),
    GT's bosses with the dungeons holding their rooms (as cross_dungeon_clean_up does later), regions marked light
    or dark world (as Main does after door shuffle), the event items (as generate_itempool places them), and every
    key door open with no key logic yet."""
    from DoorShuffle import reassign_boss
    from ItemList import event_placements
    from Regions import mark_light_dark_world_regions
    from Rules import rules_sandbox
    dungeons = [d for d in world.dungeons if d.player == player]
    bosses = {d: dict(d.bosses) for d in dungeons}
    doors = [(door, door.smallKey) for door in world.doors if door.player == player]
    had_logic, key_logic = player in world.key_logic, world.key_logic.get(player)
    events = [world.get_location(name, player) for name, _ in event_placements(world, player)]
    kept_events = [(loc, loc.item, loc.event) for loc in events]
    worlds = [(r, r.is_light_world, r.is_dark_world) for r in world.get_regions(player)]
    try:
        mark_light_dark_world_regions(world, player)
        for loc, (_, event) in zip(events, event_placements(world, player)):
            loc.item, loc.event = ItemFactory(event, player), True
            loc.item.location = loc
        gt = world.get_dungeon('Ganons Tower', player)
        for builder in world.dungeon_layouts[player].values():
            for region, key in (('GT Ice Armos', 'bottom'), ('GT Lanmolas 2', 'middle'), ('GT Moldorm', 'top')):
                if key in gt.bosses:
                    reassign_boss(region, key, builder, gt, world, player)
        for door, _ in doors:
            door.smallKey = False
        world.key_logic[player] = {}
        with rules_sandbox(world, player):
            yield
    finally:
        for r, light, dark in worlds:
            r.is_light_world, r.is_dark_world = light, dark
        for loc, item, event in kept_events:
            loc.item, loc.event = item, event
        for d in dungeons:
            d.bosses.clear()
            d.bosses.update(bosses[d])
        for door, small in doors:
            door.smallKey = small
        if had_logic:
            world.key_logic[player] = key_logic
        else:
            world.key_logic.pop(player, None)


def escape_needs(world, player):
    """In standard, before key doors are chosen: the fewest items that deliver Zelda, in the order their gates open.
    Rules are set without key rules (every key door open) and undone afterwards. None when the escape can't be
    finished even with every item."""
    from Rules import set_rules
    with finished_world(world, player):
        set_rules(world, player, key_rules=False)
        keys = ItemFactory([name for name, info in item_table.items() if info[2] in ('SmallKey', 'BigKey')], player)
        candidates = ItemFactory(ESCAPE_CANDIDATES, player)

        def state_with(items):
            state = CollectionState(world)
            for item in keys + items:
                state.collect(item, True)
            state.sweep_for_events()
            return state

        def delivered(items):
            return state_with(items).has('Zelda Delivered', player)

        if not delivered(candidates):
            return None
        plan = []
        while not delivered(plan):
            state = state_with(plan)
            best_item, best, tried = None, (False, 0), set()
            for item in candidates:
                if item in plan or item.name in tried:
                    continue
                tried.add(item.name)
                opened = state_with(plan + [item])
                gain = (delivered(plan + [item]),
                        len(opened.reachable_regions[player]) - len(state.reachable_regions[player]))
                if gain > best:
                    best_item, best = item, gain
            if best_item is not None:
                plan.append(best_item)
                continue
            together = items_opening_a_gate(state, [item for item in candidates if item not in plan], player)
            if together is None:
                return None
            plan += together
        for item in reversed(list(plan)):
            if delivered([x for x in plan if x is not item]):
                plan.remove(item)
        reach = []
        for k in range(len(plan)):
            state = state_with(plan[:k])
            reach.append({loc for region in state.reachable_regions[player] for loc in region.locations})
        return EscapeNeeds([item.name for item in plan], reach)


def items_opening_a_gate(state, remaining, player):
    """When no single item opens the escape further: the fewest items that together open one connection out of the
    reached regions that every remaining item opens (a gate needing two items, or one of several and another), or
    None. Judges each connection's own rule, without sweeping."""
    def opens(exit, items):
        with_items = state.copy()
        for item in items:
            with_items.collect(item, True)
        return exit.access_rule(with_items)

    best = None
    for region in list(state.reachable_regions[player]):
        for exit in region.exits:
            if (exit.connected_region is None or exit.connected_region in state.reachable_regions[player]
               or not opens(exit, remaining)):
                continue
            needed = [item for item in remaining if not opens(exit, [x for x in remaining if x is not item])]
            while not opens(exit, needed):
                extra = next((item for item in remaining if item not in needed and opens(exit, needed + [item])), None)
                if extra is None:
                    break
                needed.append(extra)
            if opens(exit, needed) and (best is None or len(needed) < len(best)):
                best = needed
    return best
