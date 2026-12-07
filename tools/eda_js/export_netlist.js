// 导出 JLCEDA 原生网表（.enet）。
// 用途：把两个工程（云端原件 / 本地重建件）的网表导出来做等价性比对。
// 返回 base64 而不是文本：观测量里含中文，走 CLI 的文本通道会被终端编码改写。
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
const type = args.type || 'JLCEDA';

const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
if (!pages || !pages.length) throw new Error('no schematic pages');

const tabId = await eda.dmt_EditorControl.openDocument(pages[0].uuid);
if (!tabId) throw new Error('openDocument failed');

// 文档已就绪时 waitForDocumentReady 可能永不 resolve，必须带超时兜底
await Promise.race([
  eda.dmt_EditorControl.waitForDocumentReady(tabId),
  new Promise((r) => setTimeout(r, 5000)),
]);

const f = await eda.sch_ManufactureData.getNetlistFile(args.fileName || 'netlist', type);
if (!f) throw new Error('getNetlistFile returned undefined: ' + type);

const bytes = new Uint8Array(await f.arrayBuffer());
let bin = '';
const CH = 0x8000;
for (let i = 0; i < bytes.length; i += CH) {
  bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
}
return { type, name: f.name || '', size: bytes.length, b64: btoa(bin) };
