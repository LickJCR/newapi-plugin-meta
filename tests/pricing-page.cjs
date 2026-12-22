// Offline check for the calculator. No dependencies, network or browser needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = name => fs.readFileSync(path.join(__dirname, '..', 'examples', name), 'utf8');
const html = read('pricing.html');
const elements = {}, created = [];
const element = () => ({
  append() {}, selectedIndex: 0,
  get valueAsNumber() { return this.value === '' ? NaN : Number(this.value); }
});
for (const match of html.matchAll(/<[^>]* id="([^"]+)"[^>]*>/g)) {
  elements[match[1]] = element();
  const preset = match[0].match(/ value="([^"]+)"/);
  if (preset) elements[match[1]].value = preset[1];
}
elements.spec.textContent = html.match(/id="spec">(.+?)<\/script>/)[1];
assert.deepEqual(JSON.parse(elements.spec.textContent), JSON.parse(read('prices-usd.json')));
const buttons = [...html.matchAll(/data-rate="([^"]+)"/g)].map(m => ({dataset: {rate: m[1]}}));
let change;
const document = {
  getElementById: id => elements[id], createElement: tag => { const e = element(); created.push(e); return e; },
  querySelectorAll(selector) { assert.equal(selector, '[data-rate]'); return buttons; },
  addEventListener(type, handler) { assert.equal(type, 'input'); change = handler; }
};
vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], {document}, {timeout: 1000});
const cost = () => elements.vcost.textContent.replace(/[\s,]/g, '');
assert.equal(elements.ids.value, 'muse-video-2.0');
assert.equal(elements.cost.textContent, '$0.1565');
assert.equal(cost(), '标准价$0.32×1＝客户价$0.32约160000额度');
assert.equal(buttons.length, 3);
for (const [i, [rate, usd, quota]] of [[0.8, 0.256, 128000], [1, 0.32, 160000], [1.2, 0.384, 192000]].entries()) {
  buttons[i].onclick();
  assert.equal(cost(), '标准价$0.32×' + rate + '＝客户价$' + usd + '约' + quota + '额度');
}
function update(input, output, ratio) {
  elements.vi.value = input;
  elements.vo.value = output;
  elements.vr.value = ratio;
  change();
}
update(4, 4, 1);
assert.equal(elements.hold.textContent, '预扣 $2.72　退款 $2.08');
update(30, 5, 1);
assert.equal(elements.hold.textContent, '预扣 $2.72　补扣 $0.08');
elements.requested.value = 5;
update(30, 5, 0.8);
assert.equal(elements.hold.textContent, '预扣 $2.24　无差额');
elements.requested.value = 3;
change();
assert.match(elements.hold.textContent, /^请检查/);
elements.requested.value = 4;
update(2.5, 4, 0.8);
assert.equal(cost(), '标准价$0.52×0.8＝客户价$0.416约208000额度');
update(4.5, 6, 1.2);
assert.equal(cost(), '标准价$0.84×1.2＝客户价$1.008约504000额度');
for (const bad of [[-1, 4, 1], [31, 4, 1], [0, 3, 1], [0, 4.5, 1], [0, 31, 1],
                   [0, 4, -1], ['', 4, 1], [0, 4, ''], [0, 4, 1e18]]) {
  update(...bad);
  assert.match(cost(), /^请输入/);
  assert.match(elements.hold.textContent, /^请检查/);
}
elements.nine.onclick();
assert.equal(elements.ids.value.split(',').length, 9);
assert.ok(!elements.ids.value.includes('sam-3.1'));
console.log('PASS pricing spec, text and video, presets, adjustments, invalid inputs and model selection');

const taskButtons = created.filter(e=>e.textContent==='复制图片任务表达式');
assert.equal(taskButtons.length, 2);
const spec=JSON.parse(elements.spec.textContent);
for (const id of ['muse-image-1.0','muse-image-2.0']) {
 const task=spec.plugin_expressions['meta-muse-video::'+id];
 assert.equal(task,'tier("image", u("image_count") * 0.01)');
 assert.notEqual(task,spec.model_expressions[id]);
 assert.ok(created.some(e=>e.textContent===task));
}
