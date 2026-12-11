// Exercise the actual browser request encoder and filter state against HTTP.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[2], 'utf8');
const controls = new Map();
const requests = [];
let pagination;
let lastRows;
const context = {
  URLSearchParams,
  fetch: async (path) => {
    const url = new URL(path, process.argv[3]);
    assert(url.searchParams.size <= 20);
    for (const [key, value] of url.searchParams)
      if (key.startsWith('filter.')) assert.notEqual(value, '');
    requests.push(url);
    return fetch(url);
  },
  el: () => ({ append() {}, replaceChildren() {} }),
  labels: {},
  select: (_, key, values, value, change) => {
    const control = { options: values.map(([value]) => ({ value, disabled: false })), change };
    controls.set(key, control);
    return control;
  },
  table: (_, rows) => { lastRows = rows; },
  pager: (_, data, previous, next) => { pagination = { data, previous, next }; },
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('async function api('), source.indexOf('let busy =')), context);
vm.runInContext(source.slice(source.indexOf('async function csvBrowser('), source.indexOf('async function projectView(')), context);
(async () => {
  await context.csvBrowser({ append() {} }, 'wide:rows.csv', 'Wide table');
  assert(controls.size >= 20);
  for (const control of controls.values()) {
    await control.change('a &+=中文');
    assert.equal(requests.at(-1).searchParams.get('filter.' + [...controls].find(([, c]) => c === control)[0]), 'a &+=中文');
    await control.change('');
    assert.equal(requests.at(-1).searchParams.size, 3);
  }
  const keys = [...controls.keys()];
  for (const key of keys.slice(0, 17)) await controls.get(key).change('a &+=中文');
  assert.equal(requests.at(-1).searchParams.size, 20);
  assert(controls.get(keys[17]).options.find((o) => o.value !== '').disabled);
  assert(!controls.get(keys[0]).options.find((o) => o.value !== '').disabled);
  await pagination.next();
  assert.equal(pagination.data.offset, 25);
  assert.equal(pagination.data.total, 30);
  assert.equal(lastRows.length, 5);
  await controls.get(keys[0]).change('');
  assert(!controls.get(keys[17]).options.find((o) => o.value !== '').disabled);
  await controls.get(keys[17]).change('a &+=中文');
  assert.equal(requests.at(-1).searchParams.size, 20);
  assert.equal(pagination.data.offset, 0);
  console.log('Wide CSV browser state, encoding, boundary and pagination passed.');
})().catch((error) => { console.error(error); process.exitCode = 1; });
