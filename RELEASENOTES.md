# Door Randomizer 2.0 (Beta)

## 2.0.2

* Generation: key door layouts that can't be satisfied are rejected quickly instead of stalling generation
* Standard: fewer failures when door shuffle puts a room that needs an item on the way to Zelda
* Key logic: hybrid glitches run partial key logic (experimental doesn't account for hybrid glitch entries); with vanilla doors, partial and dangerous are no longer switched to experimental
* Spoiler: standard no longer lists some Hyrule Castle doors twice, once under Agahnim's Tower
* Customizer: exported worlds load back in standard with shuffled entrances and in classic standard; fixed a hang loading some exported worlds
* Customizer: `old_man_sq` lets save & quit while escorting the lost old man offer Link's House or Sanctuary (`two_options`), or those plus restarting with him (`three_options`). See [Customizer](docs/Customizer.md)
* All 1.5.11 fixes

## Beta Testing

Please report in #bug-reports, with your spoiler log:
* Any seed you can't beat without glitches
* Key logic that looks wrong, such as a key door you were expected to open without enough keys
