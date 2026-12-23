# SPA Theme Tool

> [!NOTE]
> Yes, this is almost entirely written by an LLM. Do with that what you will.

An unofficial, hobbyist tool for viewing, extracting, and replacing the user-interface images inside a Volvo SPA head-unit application VBF file, so you can recolour or re-skin the infotainment themes.

![Preview of the 51 colour presets](Themes/_preview.png)

> [!CAUTION]
> **Patching and flashing firmware can permanently damage your car's head unit.** This software is provided as is, with no warranty. You use it entirely at your own risk, and the authors accept no responsibility for any damage. Read the [Disclaimer](#disclaimer) before you use it.

> [!IMPORTANT]
> **This project is not affiliated with Volvo in any way**, and **no VBF files are included or will be provided.** You must supply your own. See [Not affiliated with Volvo](#not-affiliated-with-volvo) and [VBF files are not provided](#vbf-files-are-not-provided).

## What it does

A VBF file is a firmware container used to load software onto the car's control units. The head unit's application VBF contains a FAT32 disk image, and inside that image is an archive (`image.iarc`) holding the pictures the interface is drawn with: buttons, backgrounds, home screen tiles, and so on, in several skins.

This tool opens that file on your PC and lets you:

- **Recolour a theme.** Pick a skin and one of 51 colour presets (16 hues, each in normal, dark, and light, plus white, silver, and grey). The tool finds the skin's accent colour and shifts it to the new colour, with a before and after preview. The list starts with **Current** (leave the file as it is) and **Stock** (put the original factory images back, for a file that has already been recoloured).
- **Pick any colour.** The **Custom colour** tab has a colour picker: drag in the colour square and along the hue bar, or type an exact hex code (`#7A3CFF`, or short `#7CF`) or RGB values. The "After patching" preview follows live as you drag. The skin's main accent shade becomes exactly the colour you chose, and its darker and lighter shades keep their relation to it.
- **Replace the home screen background, within limits.** The stock background is a plain image of a few hundred bytes, and a replacement has to pack into exactly those bytes (see below). A plain colour fits; a photo does not, and the tool says so instead of rearranging the file to make room.
- **Browse and extract images.** List every image in the archive by folder and skin, and export them as ordinary image files.
- **Replace images.** Swap a single image, or import a whole folder of edited images. Replacements are matched by file name and can be resized to the original dimensions automatically. Each one has to pack into the same number of bytes as the image it replaces.
- **Write a patched VBF.** Nothing in the firmware image is ever moved. Every new image is written over the old one at exactly the same length, so the file allocation table, the directories, the archive's index, and every other file stay byte-for-byte as they were; the tool checks this itself and refuses to write a file if anything else changed. An image that cannot be packed into the original's bytes is refused rather than squeezed in by moving its neighbours. Only the compressed data around the changed bytes is re-encoded, and the block and file checksums are updated. The tool then unpacks the new file again and checks every block and every file against what it expected before it reports success.

To hit the exact length, the tool searches for a PNG encoding of the new picture that is precisely as long as the original. The pixels you see are kept exactly whenever that is possible. For a small share of the tiny button images no exact-length encoding of the recoloured pixels exists; there, some of the new colour values are moved by a level or so out of 255 (the log says which images and by how much). With the presets, on the firmware this was developed against, that is 1 level; a strong custom colour can need a few more on the odd button image. Transparency is never changed.

The original VBF is never modified. The output is written next to it as `<name>_patched.vbf`, and the tool refuses to overwrite the input file.

### What it does not do

- **It does not flash anything to the car.** It only produces a file on your PC. Getting that file into a head unit needs separate tools and knowledge that are outside the scope of this project.
- **It cannot re-sign firmware.** If a VBF carries a signature or verification block, the tool warns you that it cannot regenerate it. A head unit that checks that signature may reject the patched file.
- **It only handles the head-unit application image.** That is the large VBF that contains the FAT32 image. Kernel and data VBFs are not supported.
- **It does not guarantee that a patched file is safe.** The built-in verification proves that the file is internally consistent. It does not prove that your car will accept it or behave correctly with it.

## Requirements

- Windows
- Python 3 with Tkinter (included in the standard python.org installer)
- [Pillow](https://pypi.org/project/pillow/): `pip install pillow`
- [zopfli](https://pypi.org/project/zopfli/): `pip install zopfli`. It packs images tighter. The tool starts without it, but some recoloured images then cannot be packed into their original size and are refused.
- The .NET Framework 4 C# compiler (`csc.exe`), which ships with Windows.
- Your own VBF file

## Usage

### Graphical interface

Double-click `SPA Theme Tool.bat`, or run:

```
python spa_theme_tool.py
```

**Simple mode** (the default):

1. Click **Open VBF...** and choose your file. The first load takes a while, because the image has to be decompressed.
2. Pick the theme to change.
3. Pick the new colour and check the preview: choose a preset on the **Colour themes** tab, or mix your own on the **Custom colour** tab.
4. Optionally, click **Choose image...** to set your own home screen background. Only a very simple picture, such as a plain colour, fits in the space the stock background uses; anything else is refused.
5. Click **Patch VBF**.

**Advanced mode** (tick the checkbox at the top right) shows every image in the archive. From there you can filter by folder and skin, extract the images shown, replace a selected image, import a folder of edited images, revert changes, and patch. A status line shows whether every replacement fits in the place of its original; the file can only be patched when they all do.

### Command line

```
python spa_theme_tool.py list    <file.vbf> [--folder HomeScreen] [--skin S2]
python spa_theme_tool.py extract <file.vbf> <output-folder> [--folder ...] [--skin ...]
python spa_theme_tool.py patch   <file.vbf> <edited-folder> [--out patched.vbf] [--no-resize] [--no-loose]
```

- `--folder` selects a folder in the archive. The default is `HomeScreen`. Pass `""` for all folders.
- `--skin` is one of `S0` (Default), `S1` (ChromeRings), `S2` (Performance), `S3` (Minimalistic), or `none` for images that have no skin suffix.
- `--no-resize` keeps your replacement images at their own dimensions instead of resizing them to match the originals.
- `--no-loose` skips updating the same-named loose copies of images under the image's `Skins` folder.

A typical workflow is to `extract` a folder, edit the images in any image editor while keeping the file names, then `patch` with the edited folder.

### The `Themes` folder

`Themes` contains ready-made recoloured image sets, one folder per colour preset. To use one, open your VBF, switch to Advanced mode, choose **Import edited folder...**, and select the preset's folder. `Themes/Stock` holds the unmodified factory images that the **Stock** option restores.

### Where the tool stores data

Decompressed working copies, fitted images, and the compiled helper are kept in `%LOCALAPPDATA%\SpaThemeTool`. You can delete that folder at any time. It is rebuilt when needed.

## Not affiliated with Volvo

This is an independent, community project. It is **not affiliated with, authorised by, endorsed by, sponsored by, or in any way associated with** Volvo Car Corporation, Volvo Cars, AB Volvo, Polestar, or any of their subsidiaries, affiliates, suppliers, or dealers.

"Volvo", "Polestar", and all related names, logos, and marks are trademarks of their respective owners. They are used here only to describe what the tool is compatible with.

## VBF files are not provided

This project does **not** include any VBF files, and none will be provided. Please do not ask for them, and do not share them in issues or discussions.

- You must obtain the VBF for your own vehicle yourself, from a source you are legally entitled to use.
- VBF files contain the manufacturer's copyrighted software. You are responsible for making sure that you have the right to possess, modify, and use any file you open with this tool.
- You are responsible for choosing the correct file for your exact vehicle, hardware, and software version. A file that does not match can leave the unit unusable.

## Disclaimer

**By using this software, you acknowledge and accept all of the following.**

1. **You use this software entirely at your own risk.** It comes "as is", without warranty of any kind, express or implied, including any warranty of merchantability, fitness for a particular purpose, accuracy, or non-infringement.
2. **Modifying firmware is inherently risky.** Flashing a patched VBF can, among other things:
   - permanently disable ("brick") the head unit or other control units, which may be expensive to repair or need replacing;
   - cause the infotainment system, displays, cameras, climate controls, or other functions to misbehave or stop working;
   - affect systems that matter for safe driving;
   - void your vehicle's warranty, or lead a dealer to refuse service or software updates;
   - make the vehicle non-compliant with roadworthiness, type-approval, insurance, or other legal requirements where you live.
3. **The authors and contributors are not responsible for any damage.** To the fullest extent the law allows, they are not liable for any damage, loss, cost, or injury, whether direct, indirect, incidental, or consequential, that arises from the use or misuse of this software or of any file it produces. This includes damage to your car, its electronics, or any other property.
4. **Verification is not a guarantee.** The tool's checks confirm only that the patched file is internally consistent. They do not guarantee that it is correct, safe, or accepted by any vehicle.
5. **You are solely responsible** for what you do with this software: for the files you use, for how the output is flashed, for keeping backups of the original files, for having a way to recover the unit, and for complying with the laws, contracts, and warranty terms that apply to you.

**If you do not understand or do not accept these risks, do not use this software.**

## Thanks

A big thank you to **OpenIHU**. This tool would not have been possible without their work.

OpenIHU is a separate project. It is not responsible for this tool, and mentioning it here does not imply that it endorses or supports this tool.

## License

This software is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). Commercial use is not permitted. The "No Liability" section of the license applies in addition to the disclaimer above.
