#!/usr/bin/env node
/**
 * 前端回归测试（Node.js，零浏览器依赖）：
 * 1) app.js 全量语法校验；2) 纯函数行为断言（含 XSS 转义与红涨绿跌）；
 * 3) 模板注入契约与导出痕迹门禁；4) leader.html 脚本语法校验。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..');
const app = fs.readFileSync(path.join(ROOT, 'dashboard/app.js'), 'utf8');
const tpl = fs.readFileSync(path.join(ROOT, 'dashboard/dashboard_template.html'), 'utf8');
const leader = fs.readFileSync(path.join(ROOT, 'dashboard/leader.html'), 'utf8');
let passed = 0;
function ok(cond, msg) {
  if (!cond) throw new Error('FAIL: ' + msg);
  passed++;
  console.log('  ok', msg);
}

// 1) 语法校验
new Function(app);
ok(true, 'app.js 全量语法通过');
const leaderScripts = [...leader.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)].map(m => m[1]).filter(s => s.trim());
leaderScripts.forEach((s, i) => { new Function(s); ok(true, `leader.html script#${i} 语法通过`); });

// 2) 纯函数行为（抽取 esc → slink 段在沙箱执行）
const start = app.indexOf('function esc(v){');
const end = app.indexOf('// ===== 概览 =====');
ok(start > 0 && end > start, '定位前端纯函数段');
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(app.slice(start, end) + '\nthis.__api={esc,fnum,sign,cls,color,slink};', sandbox);
const { esc, fnum, sign, cls, color, slink } = sandbox.__api;
ok(esc('<img src=x onerror="alert(1)">\'&') === '&lt;img src=x onerror=&quot;alert(1)&quot;&gt;&#39;&amp;', 'esc 转义 & < > " \'');
ok(esc(null) === '' && esc(undefined) === '', 'esc 空值安全');
ok(cls(1.2) === 'up' && cls(-1.2) === 'down' && cls(0) === '', 'cls 涨跌样式');
ok(color(1) === '#ef5c63' && color(-1) === '#27c58a', '红涨绿跌口径一致');
ok(sign(2.5) === '+2.50' && sign(-2.5) === '-2.50', 'sign 带符号格式化');
ok(fnum(1234.5, 2).includes('1,234.50'), 'fnum 千分位格式化');
ok(slink('600519', '<b>茅台</b>').includes('&lt;b&gt;茅台&lt;/b&gt;'), 'slink 名称经转义');

// 3) 模板契约与导出痕迹门禁
ok(tpl.includes('const DATA = __DATA__;'), '模板保留 DATA 注入占位符');
ok(tpl.includes('const BUILD_ID = "__BUILD_ID__";'), '模板保留 BUILD_ID 注入占位符');
ok(tpl.includes('<script src="app.js"></script>'), '模板引用独立 app.js');
ok(!/data-page-node-id|data-pnid-children|<!--pnid:/.test(tpl + app), '设计工具导出痕迹已清零');
ok(!app.includes('__DATA__') && !app.includes('__BUILD_ID__'), 'app.js 不含注入占位符');

// 4) 选股器头部集中度纯函数
const headFn = leader.match(/function headLimit\([^\n]*\n/);
ok(!!headFn, '定位 leader.html headLimit 纯函数');
const lbox = {};
vm.createContext(lbox);
vm.runInContext('function scSorter(a,b){return Number(b.score||0)-Number(a.score||0)||Number(b.amount||0)-Number(a.amount||0)}\n'
  + headFn[0] + '\nthis.__api={headLimit};', lbox);
const sampleRows = [
  {code: '000001', score: 40, amount: 10}, {code: '000002', score: 90, amount: 5},
  {code: '000003', score: 70, amount: 30}, {code: '000004', score: 70, amount: 20},
];
const top2 = lbox.__api.headLimit(sampleRows, 2);
ok(top2.length === 2 && top2[0].code === '000002' && top2[1].code === '000003', 'headLimit 按强度分与成交额降序取前 N');
ok(lbox.__api.headLimit(sampleRows, 0).length === 4, 'headLimit 设为 0 表示不限');
ok(lbox.__api.headLimit(sampleRows, 99).length === 4, 'headLimit 大于候选数时安全返回');

console.log(`FRONTEND TESTS: ${passed}/${passed} PASS`);
