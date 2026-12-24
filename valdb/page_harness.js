// Runs web/armor.html's script without a browser: node page_harness.js page.html < code
// The code sees everything the page's script defines; what it returns is printed as JSON.
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8'), code = fs.readFileSync(0, 'utf8');
const script = html.slice(html.indexOf('<script>') + 8, html.lastIndexOf('</script>'));
const els = {}, node = () => ({ children: [], dataset: {}, style: {}, innerHTML: '', textContent: '', value: '', hidden: false,
  classList: { toggle() {}, contains: () => false, add() {}, remove() {} }, querySelector: () => null, focus() {}, scrollLeft: 0,
  get firstElementChild() { return this.first ??= node(); } });
const store = {};
const document = { getElementById: id => els[id] ??= node(), addEventListener() {}, createElement: node };
const localStorage = { getItem: k => store[k] ?? null, setItem(k, v) { store[k] = String(v); } };
const out = new Function('document', 'localStorage', 'confirm', script + '\n;return (() => {' + code + '\n})();')(document, localStorage, () => true);
process.stdout.write(JSON.stringify(out));
