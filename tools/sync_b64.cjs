// Refreshes CHILD_GLB_B64 / ADULT_GLB_B64 / CHILD_3DS_GLB_B64 / ADULT_3DS_GLB_B64 /
// CHILD_REMAKE_GLB_B64 / ADULT_REMAKE_GLB_B64 in app3d.js from the .glb files, and writes armor_remake.js
// (adult Link's Remake Goron and Zora armor) from theirs.
const fs = require('fs'), path = require('path');
const root = path.join(__dirname, '..'), f = path.join(root, 'app3d.js');
let s = fs.readFileSync(f, 'utf8');
for (const [k, g] of [['CHILD_GLB_B64', 'object_link_child.glb'], ['ADULT_GLB_B64', 'object_link_boy.glb'], ['CHILD_3DS_GLB_B64', 'object_link_child_3ds.glb'], ['ADULT_3DS_GLB_B64', 'object_link_boy_3ds.glb'], ['CHILD_REMAKE_GLB_B64', 'object_link_child_remake.glb'], ['ADULT_REMAKE_GLB_B64', 'object_link_boy_remake.glb']])
  s = s.replace(new RegExp('const ' + k + '="[^"]*"'), () => 'const ' + k + '="' + fs.readFileSync(path.join(root, g)).toString('base64') + '"');
fs.writeFileSync(f, s);

const b64 = (g) => fs.readFileSync(path.join(root, g)).toString('base64');
fs.writeFileSync(path.join(root, 'armor_remake.js'),
  '// Adult Link\'s Remake Goron and Zora armor, written by tools/sync_b64.cjs from the .glb files; app3d.js loads\n' +
  '// it with the Remake models.\n' +
  'export const ADULT_REMAKE_GORON_GLB_B64="' + b64('object_link_boy_remake_goron.glb') + '";\n' +
  'export const ADULT_REMAKE_ZORA_GLB_B64="' + b64('object_link_boy_remake_zora.glb') + '";\n');
