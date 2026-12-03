# Kikou Seiki Unitron English preview

This work-in-progress English translation of the Neo Geo Pocket Color game uses the proportional 5×8 font from the Odysselya translation.

## Preview coverage

- The opening menus, character setup, and scrolling prologue. The crawl uses blue text with its original drop shadow and extra row spacing to keep the top rows from breaking up.
- Main story scenes through Yggdrasil's core and the Agastia sequence, plus the Albaris Palace visits and Faina's 50-question quiz.
- World Map destinations and checkpoint choices, Albaris location labels, the shrine status display, treasure chests, parts shop menus and dialogue, and Carrier dialogue for departure, inventory, and Hangar actions.
- Optional town conversations with Arkis, Sayaka, Sirius, and Lanza, including dungeon tips, guild follow-ups, Sirius's scenes with Satella, and Lanza's return to the Arena.
- Battle commands, enemy names and moves, weapon info, skills, combat and reward messages, and all named equipment entries. Normal and Talk modes include partner and Erel support calls.
- Unitron Arena entry, grade selection, and tournament rewards, plus Carrier item effects and equipment details.
- Link Mode setup and help, Link Arena menus, battle wagers and results, and item trade dialogue.
- All 17 pages of the main-menu Help, including the element chart, dungeon objects, battle commands, development, and Erel care.

Some optional scenes and interface messages are still in progress.

## Build the preview

Use your own 2,097,152-byte Japanese retail ROM with CRC32 `F029F1C0`. You can pass its path with `--rom`. By default the build looks for `Kikou Seiki Unitron - Sono Tsuide. Hikari Umareru Chi Yori. (Japan).ngc` in the project directory.

Build with Python 3.10 or later and [Macroassembler AS](https://github.com/flamewing/asl-releases/releases). With `asw` and `p2bin` on your PATH, run `python build.py`. If the tools are elsewhere, supply their paths.

```powershell
python build.py --asw .scratch/asl/asw.exe --p2bin .scratch/asl/p2bin.exe
```

The build writes `build/unitron-english-preview.ngc` and `build/unitron-english-preview.ips`. Apply the IPS to a clean copy of the Japanese ROM. The patched ROM is 4 MiB. The repository contains the source and tooling. ROMs, generated patches, and save files stay local.

## Saving

On the Albaris town map, enter the **Carrier**, select **Save**, move left to **Yes**, and confirm with **A**. On the title screen, choose **Load Game** and select your file.

The renderer and font data live in the expanded ROM bank so cartridge saves can use the original flash area. Saving and reloading were verified with Beetle NeoPop.

## Headless checks

```powershell
python headless.py --core .scratch/mednafen_ngp_libretro.dll --menus --out build/qa/menus
python headless.py --core .scratch/mednafen_ngp_libretro.dll --battle --out build/qa/battle
python headless.py --core .scratch/mednafen_ngp_libretro.dll --sample-crawl --out build/qa/crawl
python headless.py --core .scratch/mednafen_ngp_libretro.dll --workshop --out build/qa/workshop
```

The headless route uses the [Beetle NeoPop core](https://docs.libretro.com/library/beetle_neopop/), starts with an isolated save directory, and captures the translated screens in `build/qa/` by default. Add `--partner-steps 1` and a different output path to check the next partner's route.

## Editing the translation

Menus and dialogue compose glyphs at runtime. The scrolling prologue uses precomposed tiles from the same font and the game's native player-name insertion. The Odysselya glyph bitmaps in `font.json` are distributed under the terms in `LICENSE-font.txt`.

| Scenes | Files |
| --- | --- |
| Prologue, workshop, shrine, and Meris | `prologue.json`, `workshop.json`, `shrine.json`, `meris.json` |
| Guild trial and first assignment | `albaris.json`, `silver-lake.json`, `bandit-job.json`, `verdant-forest.json` |
| Rafias, Mirage Tower, and guild briefings | `rafias.json`, `rafias-return.json`, `mirage-tower.json`, `mirage-briefing.json` |
| Door of Fate and post-credits scenes | `door-of-fate.json`, `postgame-epilogue.json`, `postgame-tower.json`, `postgame-guild.json`, `postgame-gate.json` |
| Optional town conversations | `town-arkis.json`, `town-guild.json`, `town-sayaka*.json`, `town-sirius-*.json`, `town-lanza*.json` |
| Yggdrasil | `yggdrasil-trials.json`, `yggdrasil-core.json`, `yggdrasil-merchant.json`, `yggdrasil-town.json` |
| Palace visits and Faina's quiz | `palace-arrival.json`, `palace-faina.json`, `palace-myun.json`, `palace-quiz-rules.json`, `palace-quiz-1-25.json`, `palace-quiz-26-50.json` |
| Unitron Arena and Carrier item effects | `arena.json`, `carrier-effects.json` |
| Link Mode setup, help, and lobby | `link-intro.json`, `link-lobby.json` |
| Link battle wagers, results, and item trades | `link-wager.json`, `link-results.json`, `link-trade.json` |
| Main-menu Help | `help-basics.json`, `help-combat.json`, `help-workshop.json` |

Dialogue entries use source ROM offsets and up to two lines of English. The build checks pixel widths, including space for inserted player, partner, and Erel names.

The Carrier files `carrier-field.json`, `carrier-items.json`, and `carrier-hangar.json` use decimal row numbers from the partner dialogue table. A row can supply one message or ten partner-specific messages.

`items.json`, `equipment.json` and `skills.json` are indexed by zero-based ROM table entries. Each entry contains the menu name followed by the description. The build checks names and descriptions against their window widths and wraps equipment descriptions to two lines. Ten Erel core aliases retain their original description pointers, which reference shared cries.

`battle.json` maps source table offsets to English lines. Each entry has a Normal message and can supply one shared message or ten partner-specific messages for Talk mode. Each mode keeps the game's original speaker and portrait selection. Tokens such as `{FOE}`, `{WEAPON}` and `{N}` insert values supplied by the game.

`enemy-names.json` uses the in-game enemy IDs. `enemy-moves.json` uses zero-based move table indexes. Both use hexadecimal keys.
