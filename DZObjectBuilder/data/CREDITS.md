# Ported code

## DayZ Model Tools

The modules in `fit/` (and the kind panels of the DayZ tab that drive them) are ported from the
**DayZ Model Tools** Blender add-on, released under the MIT License, Copyright (c) 2026 its authors.
Each ported file keeps a header saying so. The algorithms are DMT's; the integration with this add-on
(LOD properties, materials, export, packing) and the English texts are this fork's.

DMT shipped data derived from Bohemia Interactive's game files (vanilla templates, special LODs,
reference bodies, grips). None of it is included here: the same data is built from the user's own
unpacked game data (`P:\DZ`) into the Blender user folder by `fit/library.py` and the
`fit/vanilla_*.py` builders.

MIT License

Copyright (c) 2026

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN
AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

# Bundled assets

## dayz_master_rig.blend

The DayZ character master rig (armature `_DayZ_Character`, camera and helper
gizmos) bundled here is taken from the **DayZ Blender Animation Plugin** demo
(`JD_Master_Rig (No IK Bones).blend`), released under the MIT License.

- Original author: MrTea
- Testing and plugin editing: HunterZ
- Additional: jdfnc24, Sajid_Alfa, Nazzgy, sysrover
- Inspiration: DTZxPorter
- Project: DayZ Animation Plugin Demo (InclementDab's DayZ Mod Template)

It is used to give a ready, animation-ready DayZ character rig for retargeting
and for testing garment weighting against imported `.xob` bodies.

### MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN
AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
