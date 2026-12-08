# Door Randomizer 2.0 (Beta)

## 2.0.2

* Dungeon Entrances: new `free` setting. Entrance shuffle also decides which dungeon each entrance and drop leads into, so any dungeon can have any number of entrances. Needs entrance shuffle and door shuffle that mixes dungeons; the Skull Woods setting decides how the forest is split. See [Dungeon Entrances](README.md#dungeon-entrances)
* Dungeon Entrances: in standard, Hyrule Castle owns at most 2 entrances besides its south entrance and Sanctuary
* Dungeon Entrances: `free` seeds fail generation slightly more often
* Generation: key door layouts that can't be satisfied are rejected quickly instead of stalling generation
* Standard: fewer failures when door shuffle puts a room that needs an item on the way to Zelda
* Key logic: hybrid glitches run partial key logic (experimental doesn't account for hybrid glitch entries); with vanilla doors, partial and dangerous are no longer switched to experimental
* Spoiler: standard no longer lists some Hyrule Castle doors twice, once under Agahnim's Tower
* Customizer: exported worlds load back in standard with shuffled entrances and in classic standard; fixed a hang loading some exported worlds
* Customizer: `old_man_sq` lets save & quit while escorting the lost old man offer Link's House or Sanctuary (`two_options`), or those plus restarting with him (`three_options`). See [Customizer](docs/Customizer.md)
* Pottery/Drops: pot and enemy drop items picked up in shop rooms, such as the upgrade fairy cave, now count toward the item and dungeon key totals
* Pit/Warp Shuffle: a warp into the Skull Woods boss room no longer moves Link back to where he warped from when he touches the boss (seen with boss shuffle and Armos Knights)
* Smaller Dungeon Generation: holes no longer drop into their vanilla rooms in another dungeon; the spoiler and customizer export now record the setting
* All 1.5.11 fixes

## Beta Testing

Please report in #bug-reports, with your spoiler log:
* Any seed you can't beat without glitches
* Key logic that looks wrong, such as a key door you were expected to open without enough keys
