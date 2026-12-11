import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';

const ok = r => {
  assert(r.status >= 200 && r.status < 300, `HTTP ${r.status}: ${r.error?.code || ''} ${r.error?.message || ''}`);
  return r.data;
};

export const cases = [
  {
    id: 'V31',
    title: '名单维护员与管理员绑定全员柜位及防越权提权',
    refs: ['F01', '柜位绑定'],
    async run(t) {
      const roster = await t.page('hejiayi');
      await t.nav(roster, 'people');
      for (const [uid, fl, dr, code] of [['chensiyu', '7', '018', '001349947'], ['zhangzihan', '8', '012', '0001652112']]) {
        await roster.locator(`[data-edit-person="${uid}"]`).click();
        await roster.locator('#person-form').waitFor();
        assert.equal(await roster.locator('#person-form [name="admin"]').count(), 0);
        await roster.locator('#person-form [name="floor"]').fill(fl);
        await roster.locator('#person-form [name="door"]').fill(dr);
        await roster.locator('#person-form [name="cabinetCode"]').fill(code);
        const [resp] = await Promise.all([
          roster.waitForResponse(r => r.request().method() === 'PATCH' && new URL(r.url()).pathname === '/api/v1/people/' + uid),
          roster.locator('#person-form button[type="submit"]').click(),
        ]);
        assert.equal(resp.status(), 200);
        await roster.locator('#overlay').waitFor({state: 'hidden'});
      }
      await t.snap(roster, 'roster-cabinet-bindings');
      // Duplicate cabinet binding via /people must be rejected with 409
      assert.equal((await t.api('hejiayi', 'PATCH', '/people/liwenjing', {floor: '7', door: '018'})).status, 409);
      assert.equal((await t.api('hejiayi', 'PATCH', '/people/zhangzihan', {admin: true})).status, 403);
      assert.equal((await t.api('hejiayi', 'PATCH', '/people/chensiyu', {active: false})).status, 403);
      const people = ok(await t.api('wangduo', 'GET', '/people'));
      const csy = people.find(p => p.id === 'chensiyu');
      assert.deepEqual([csy.floor, csy.door, csy.cabinetDoor, csy.cabinetCode], ['7', '018', '7-018', '001349947']);
    },
  },
  {
    id: 'V32',
    title: '提单勾选人员自动带出带楼层柜门、跨楼层7-8合单与历史快照隔离',
    refs: ['F02', '跨楼层合单'],
    async run(t) {
      ok(await t.api('wangduo', 'PATCH', '/people/chensiyu', {floor: '7', door: '002'}));
      ok(await t.api('wangduo', 'PATCH', '/people/zhangzihan', {floor: '8', door: '005'}));
      const a = await t.page('chensiyu');
      await t.form(a, {
        users: ['chensiyu', 'zhangzihan'],
        start: '2026-11-26',
        end: '2026-11-26',
        preset: 0,
        autoDoors: true,
      });
      assert.ok((await a.locator('#cf-door-count').innerText()).includes('涉及楼层：7-8 楼'));
      const chipText = await a.locator('#cf-door-list').innerText();
      assert.ok(chipText.includes('7-002') && chipText.includes('8-005'));
      await t.snap(a, 'cross-floor-auto-derived-form');
      const created = await t.submit(a);
      assert.equal(created.floor, '7-8');
      assert.equal(created.door, '7-002、8-005');
      // Listed applicant zhangzihan sees full order details in "mine"
      const zzh = await t.page('zhangzihan');
      await t.open(zzh, created.id, 'mine');
      assert.ok((await zzh.locator('#panel-body').innerText()).includes('7-002、8-005'));
      await t.snap(zzh, 'listed-applicant-full-detail');
      await t.close(zzh);
      // Approve and verify changing person's bound door later does NOT alter historical order snapshot
      await t.act('wangzhipeng', created, 'approve');
      ok(await t.api('wangduo', 'PATCH', '/people/chensiyu', {floor: '9', door: '099'}));
      const snapOrder = ok(await t.api('liumingyuan', 'GET', `/orders/${created.id}?view=ledger`));
      assert.equal(snapOrder.floor, '7-8');
      assert.equal(snapOrder.door, '7-002、8-005');
      const floor8 = ok(await t.api('liumingyuan', 'GET', '/orders?view=ledger&floor=8'));
      assert.ok(floor8.items.some(r => r.id === created.id));
    },
  },
  {
    id: 'V33',
    title: '放大已审批水印、单笔与批量PDF/Word双格式导出及审批范围门禁',
    refs: ['F07', 'PDF双格式'],
    async run(t) {
      const autoRow = await t.order('chensiyu', {take: '09:30', back: '11:30', floor: '7', door: '018'});
      const manualRow = await t.order('zhangzihan', {take: '10:00', back: '11:00', floor: '8', door: '012'});
      const pendingRow = await t.order('liwenjing', {take: '10:15', back: '11:15', floor: '7', door: '026'});
      const rejectedRow = await t.order('zhaoyuhang', {take: '10:20', back: '11:20', floor: '7', door: '030'});
      await t.act('wangzhipeng', autoRow, 'approve');
      await t.act('wangzhipeng', manualRow, 'approve');
      await t.act('wangzhipeng', rejectedRow, 'reject', {note: '非同意件不可导出'});

      for (const fmt of ['pdf', 'docx']) {
        assert.ok([404, 409].includes((await t.api('liumingyuan', 'POST', '/exports/papers', {view: 'ledger', ids: [pendingRow.id], format: fmt})).status));
        assert.ok([404, 409].includes((await t.api('liumingyuan', 'POST', '/exports/papers', {view: 'proxy', ids: [rejectedRow.id], format: fmt})).status));
      }

      const m = await t.page('liumingyuan');
      await t.open(m, manualRow.id, 'ledger');
      await m.locator('[data-cf-action="paper"]').click();
      await m.locator('.cf-paper-preview .cf-watermark').waitFor();
      await t.snap(m, 'enlarged-watermark-preview');
      const singlePdf = await t.inspect(await t.download(m, '#cf-download-pdf', 'single-approved-pdf'));
      assert.equal(singlePdf.kind, 'pdf');
      assert.equal(singlePdf.watermark, true);
      const singleDocx = await t.inspect(await t.download(m, '#cf-download', 'single-approved-docx'));
      assert.equal(singleDocx.kind, 'docx');
      assert.equal(singleDocx.watermark, true);
      assert.equal(singleDocx.rows[2][3], '8-012');
      await t.close(m);

      await t.nav(m, 'ledger');
      await m.locator('[data-pick="' + autoRow.id + '"]').check();
      await m.locator('[data-pick="' + manualRow.id + '"]').check();
      const batchPdfZip = await t.inspect(await t.download(m, '#batch-download-pdf', 'batch-approved-pdf-zip'));
      assert.equal(batchPdfZip.kind, 'pdf-zip');
      assert.equal(batchPdfZip.files.length, 2);
      await t.snap(m, 'batch-pdf-and-docx-ledger');
    },
  },
  {
    id: 'V34',
    title: '账号自管改密与后台设密的弱密码复杂度校验',
    refs: ['F01', '口令安全'],
    async run(t) {
      const p = await t.page('zhuchenyu');
      await p.locator('#identity').click();
      await p.locator('#own-password').click();
      await p.locator('#password-form').waitFor();
      await p.locator('#password-form [name="current"]').fill(t.password);
      await p.locator('#password-form [name="new"]').fill('12345678');
      await p.locator('#password-form [name="repeat"]').fill('12345678');
      await p.locator('#password-form button[type="submit"]').click();
      await p.locator('#password-error').waitFor();
      assert.ok((await p.locator('#password-error').innerText()).length > 0);
      await t.snap(p, 'weak-password-blocked');
      assert.equal((await t.api('zhuchenyu', 'POST', '/password', {currentPassword: t.password, newPassword: 'aaaaaaaaaa'})).status, 422);
      assert.equal((await t.api('zhuchenyu', 'POST', '/password', {currentPassword: t.password, newPassword: 'zhuchenyu123'})).status, 422);

      const strong = 'StrongKey#2026';
      await p.locator('#password-form [name="new"]').fill(strong);
      await p.locator('#password-form [name="repeat"]').fill(strong);
      const [okRes] = await Promise.all([
        p.waitForResponse(r => new URL(r.url()).pathname.endsWith('/password')),
        p.locator('#password-form button[type="submit"]').click(),
      ]);
      assert.equal(okRes.status(), 200);
      await p.locator('#login-form').waitFor();
      await p.locator('#login-id').fill('zhuchenyu');
      await p.locator('#login-password').fill(strong);
      await p.locator('#login-submit').click();
      await p.locator('#new-app').waitFor();
      await t.snap(p, 'relogin-after-strong-password');
    },
  },
  {
    id: 'V35',
    title: '手机柜核对多文件导入、管理员验证过滤、管理员开柜归属与漏提判定',
    refs: ['手机柜核对', '漏提排查'],
    async run(t) {
      ok(await t.api('wangduo', 'PATCH', '/people/chensiyu', {floor: '7', door: '018', cabinetCode: '001349947'}));
      ok(await t.api('wangduo', 'PATCH', '/people/zhangzihan', {floor: '7', door: '023', cabinetCode: '0001652112'}));
      ok(await t.api('wangduo', 'PATCH', '/people/liwenjing', {floor: '8', door: '018', cabinetCode: '000299881'}));

      const zzhOrder = await t.order('zhangzihan', {start: '2026-11-26', end: '2026-11-26', take: '10:00', back: '11:30', floor: '7', door: '023'});
      const lwjOrder = await t.order('liwenjing', {start: '2026-11-26', end: '2026-11-26', take: '09:30', back: '15:00', floor: '8', door: '018'});
      await t.act('wangzhipeng', zzhOrder, 'approve');
      await t.act('wangzhipeng', lwjOrder, 'approve');

      assert.equal((await t.api('zhangzihan', 'POST', '/reconcile/analyze', {files: []})).status, 403);
      const p = await t.page('sunxiaomei');
      await t.nav(p, 'reconcile');

      const csv7 = [
        '记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜,操作截图地址',
        '191,2026-11-26 09:20:00,001349947,陈思雨,存,人脸验证,18,/shot/191.jpg',
        '192,2026-11-26 11:31:50,001349947,陈思雨,取,人脸验证,18,/shot/192.jpg',
        '193,2026-11-26 11:31:54,001349947,陈思雨,存,人脸验证,18,/shot/193.jpg',
        '194,2026-11-26 15:05:00,001349947,陈思雨,取,人脸验证,18,/shot/194.jpg',
        '195,2026-11-26 09:22:00,0001652112,张子涵,存,人脸验证,23,/shot/195.jpg',
        '196,2026-11-26 10:15:00,0001652112,张子涵,取,人脸验证,23,/shot/196.jpg',
        '197,2026-11-26 13:35:49,,管理员,管理员开,人脸验证,23,/shot/197.jpg',
        '198,2026-11-26 13:36:10,admin01,王铎1,管理员验证,人脸验证,,/shot/198.jpg',
      ].join('\n');
      const csv8 = [
        '记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜,操作截图地址',
        '301,2026-11-26 10:30:00,000299881,李文静,取,人脸验证,18,/shot/301.jpg',
      ].join('\n');
      const file7 = path.join(t.dir, '7楼手机柜导出.csv');
      const file8 = path.join(t.dir, '8楼手机柜导出.csv');
      await fs.writeFile(file7, csv7, 'utf8');
      await fs.writeFile(file8, csv8, 'utf8');

      await p.locator('#rec-file-input').setInputFiles([file7, file8]);
      await p.locator('#rec-analyze').click();
      await p.locator('[data-rec-detail]').first().waitFor();
      const viewText = await p.locator('#main').innerText();
      assert.ok(viewText.includes('过滤管理员纯验证：1 条'));
      assert.ok(viewText.includes('7-018') && viewText.includes('7-023') && viewText.includes('8-018'));
      assert.ok(!viewText.includes('王铎1'));
      await t.snap(p, 'reconcile-multi-floor-results');

      await p.locator('[data-rec-stat="missing"]').click();
      assert.equal(await p.locator('[data-rec-detail]').count(), 1);
      assert.ok((await p.locator('table.data-table tbody').innerText()).includes('张子涵'));
      await t.snap(p, 'reconcile-missing-filtered');
    },
  },
  {
    id: 'V36',
    title: '手机柜核对详情时间轴联动审批单与十三列核对报告Excel下载',
    refs: ['手机柜核对', '报告导出'],
    async run(t) {
      ok(await t.api('wangduo', 'PATCH', '/people/liwenjing', {floor: '8', door: '018', cabinetCode: '000299881'}));
      const lwjOrder = await t.order('liwenjing', {start: '2026-11-26', end: '2026-11-26', take: '09:30', back: '15:00', floor: '8', door: '018'});
      await t.act('wangzhipeng', lwjOrder, 'approve');

      const admin = await t.page('wangduo');
      await t.nav(admin, 'reconcile');
      const csv = [
        '记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜,操作截图地址',
        '301,2026-11-26 10:30:00,000299881,李文静,取,人脸验证,18,/shot/301.jpg',
        '302,2026-11-26 09:20:00,000999,朱辰宇,存,人脸验证,29,/shot/302.jpg',
        '303,2026-11-26 14:10:00,000999,朱辰宇,取,人脸验证,29,/shot/303.jpg',
      ].join('\n');
      const csvFile = path.join(t.dir, '8楼核对样本.csv');
      await fs.writeFile(csvFile, csv, 'utf8');
      await admin.locator('#rec-file-input').setInputFiles(csvFile);
      await admin.locator('#rec-analyze').click();
      await admin.locator('[data-rec-detail]').first().waitFor();

      const reportBook = await t.inspect(await t.download(admin, '#rec-export', 'reconcile-report'));
      assert.equal(reportBook.kind, 'reconcile-xlsx');
      assert.equal(reportBook.rows.length, 3);
      assert.equal(reportBook.rows[0][0], '核对日期');
      assert.equal(reportBook.rows[0][11], '核对结论');

      await admin.locator('tr', {hasText: '李文静'}).locator('[data-rec-detail]').click();
      await admin.locator('#drawer .cf-trail').waitFor();
      assert.ok((await admin.locator('#drawer').innerText()).includes(lwjOrder.id));
      await t.snap(admin, 'reconcile-timeline-drawer');
      await admin.locator(`[data-jump-order="${lwjOrder.id}"]`).click();
      await admin.locator('#drawer .cf-number').filter({hasText: lwjOrder.id}).waitFor();
      await t.snap(admin, 'reconcile-jumped-to-order');
    },
  },
  {
    id: 'V37',
    title: '设备管理员专属柜门映射页、实时重复冲突拦截与双人原子互换',
    refs: ['设备柜门映射', '一人一柜'],
    async run(t) {
      // Grant pure device role to huyue (without roster/ledger/admin)
      ok(await t.api('wangduo', 'PATCH', '/people/huyue', {device: true}));
      const dev = await t.page('huyue');
      assert.equal(await dev.locator('[data-nav="people"]').count(), 0);
      assert.equal(await dev.locator('[data-nav="cabinets"]').count(), 1);
      await t.nav(dev, 'cabinets');

      // Assign chensiyu -> 7-1 (auto-normalized to 7-001) and zhangzihan -> 7-2 (7-002)
      await dev.locator('[data-cab-door="chensiyu"]').fill('7-1');
      await dev.locator('[data-cab-door="zhangzihan"]').fill('7-2');
      await dev.locator('#cab-save-all').click();
      await dev.locator('[data-cab-row="chensiyu"] .cabinet-badge').filter({hasText: '7-001'}).waitFor();
      await dev.locator('[data-cab-row="zhangzihan"] .cabinet-badge').filter({hasText: '7-002'}).waitFor();
      await t.snap(dev, 'pure-device-cabinet-mapped');

      // Live conflict check: typing 7-001 on liwenjing immediately triggers red conflict alert and disables save
      await dev.locator('[data-cab-door="liwenjing"]').fill('7-001');
      await dev.locator('#cab-conflict-alert').waitFor();
      assert.equal(await dev.locator('#cab-save-all').isDisabled(), true);
      await t.snap(dev, 'live-cabinet-conflict-blocked');
      await dev.locator('#cab-discard-all').click();

      // Atomic swap: chensiyu (7-001 -> 7-002) and zhangzihan (7-002 -> 7-001) in one save!
      await dev.locator('[data-cab-door="chensiyu"]').fill('002');
      await dev.locator('[data-cab-door="zhangzihan"]').fill('001');
      assert.equal(await dev.locator('#cab-conflict-alert').count(), 0);
      const [swapRes] = await Promise.all([
        dev.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/v1/cabinets'),
        dev.locator('#cab-save-all').click(),
      ]);
      assert.equal(swapRes.status(), 200);
      await dev.locator('[data-cab-row="chensiyu"] .cabinet-badge').filter({hasText: '7-002'}).waitFor();
      await dev.locator('[data-cab-row="zhangzihan"] .cabinet-badge').filter({hasText: '7-001'}).waitFor();
      await t.snap(dev, 'atomic-cabinet-swap-saved');
    },
  },
  {
    id: 'V38',
    title: '多人申请输入1,2,3自动带楼层为7-001、7-002、7-003及一人一柜强校验',
    refs: ['F02', 'F07', '带楼层柜门'],
    async run(t) {
      const a = await t.page('chensiyu');
      await t.nav(a, 'mine');
      await a.locator('#new-app').click();
      await a.locator('#cf-form').waitFor();
      // Select 3 applicants matching client feedback screenshot: 胡悦、刘明远、李文静
      for (const c of await a.locator('#cf-form input[name="users"]').all()) {
        const val = await c.inputValue();
        const want = ['huyue', 'liumingyuan', 'liwenjing'].includes(val);
        if ((await c.isChecked()) !== want) await c.locator('..').click();
      }
      await a.locator('#cf-start').fill('2026-11-26');
      await a.locator('[data-preset="2"]').click(); // 全天 09:30–15:00
      await a.locator('#cf-floor').fill('7');
      await a.locator('#cf-reason').selectOption('会议使用');
      await a.locator('#cf-approver').selectOption('wangzhipeng');
      await a.locator('#cf-handler').selectOption('sunxiaomei');

      // Trying 1 single door "1" for 3 applicants MUST be blocked!
      await a.locator('#cf-door').fill('1');
      await a.locator('#cf-form button[type="submit"]').click();
      await a.locator('#cf-form-error').waitFor();
      assert.ok((await a.locator('#cf-form-error').innerText()).includes('一个设备柜号对应一人'));
      await t.snap(a, 'three-people-one-door-rejected');

      // Typing "1, 2, 3" directly on floor 7 splits & normalizes to 7-001、7-002、7-003!
      await a.locator('#cf-door').fill('1, 2, 3');
      assert.ok((await a.locator('#cf-door-count').innerText()).includes('7-001、7-002、7-003'));
      const created = await t.submit(a);
      assert.equal(created.floor, '7');
      assert.deepEqual(created.doors, ['7-001', '7-002', '7-003']);
      assert.equal(created.door, '7-001、7-002、7-003');

      await t.act('wangzhipeng', created, 'approve');
      const m = await t.page('liumingyuan');
      await t.open(m, created.id, 'ledger');
      await m.locator('[data-cf-action="paper"]').click();
      await m.locator('.cf-paper-table').waitFor();
      assert.equal(await m.locator('.cf-paper-table tr').nth(2).locator('td').nth(1).innerText(), '7-001、7-002、7-003');
      await t.snap(m, 'paper-floor-prefixed-7-001-002-003');
      const docx = await t.inspect(await t.download(m, '#cf-download', 'screenshot-fixed-docx'));
      assert.deepEqual(docx.rows[2], ['保管柜楼层：', '7 楼', '柜门号码：', '7-001、7-002、7-003']);
    },
  },
  {
    id: 'V39',
    title: '多人合单同段核验提示、零时长与倒序时分拦截及跨单同柜抢占防护',
    refs: ['F03', '同段校验', '跨单防抢占'],
    async run(t) {
      const a = await t.page('chensiyu');
      await t.form(a, {users: ['zhangzihan', 'liwenjing'], start: '2026-11-27', end: '2026-11-27', doors: ['001', '002']});
      const banner = a.locator('#cf-multi-period-note');
      await banner.waitFor({state: 'visible'});
      assert.ok((await banner.innerText()).includes('统一共用同一开柜时段'));

      // Zero-duration (10:00-10:00) and multi-day inverted time (14:00-10:00) blocked in UI and API
      await a.locator('#cf-take').fill('10:00');
      await a.locator('#cf-back').fill('10:00');
      assert.equal(await a.locator('#cf-route').getAttribute('data-route'), 'error');
      await a.locator('#cf-form button[type="submit"]').click();
      await a.locator('#cf-form-error').waitFor();
      await t.snap(a, 'zero-duration-time-blocked');

      await a.locator('[data-mode="range"]').click();
      await a.locator('#cf-end').fill('2026-11-28');
      await a.locator('#cf-take').fill('14:00');
      await a.locator('#cf-back').fill('10:00');
      await a.locator('#cf-form button[type="submit"]').click();
      assert.ok((await a.locator('#cf-form-error').innerText()).includes('晚于取设备时间'));
      await t.close(a);

      // Cross-order overlapping cabinet occupation guard for unmapped door 7-088
      const first = await t.order('zhangzihan', {start: '2026-11-27', end: '2026-11-27', take: '09:30', back: '11:30', floor: '7', door: '088'});
      const collide = await t.api('liwenjing', 'POST', '/orders', {
        users: ['liwenjing'], approver: 'wangzhipeng', handler: 'sunxiaomei',
        start: '2026-11-27', end: '2026-11-27', take: '10:00', back: '12:00',
        floor: '7', door: '088', reason: '外出办事',
      });
      assert.equal(collide.status, 409);
      assert.equal(collide.error.code, 'CABINET_OCCUPIED');
      // Non-overlapping afternoon slot on 7-088 succeeds!
      const pmOk = await t.order('liwenjing', {start: '2026-11-27', end: '2026-11-27', take: '13:30', back: '15:00', floor: '7', door: '088'});
      assert.ok(first.id !== pmOk.id);
    },
  },
  {
    id: 'V40',
    title: '四模块全链路联动：柜门映射 → 跨楼层自动带柜提单 → 制单台账 → 手机柜核对',
    refs: ['全链路联动', '设备柜门映射', '手机柜核对'],
    async run(t) {
      // 1. Device manager sunxiaomei configures 7-001 (huyue), 7-002 (liumingyuan), 8-001 (liwenjing, same door 001 on floor 8!)
      const dev = await t.page('sunxiaomei');
      await t.nav(dev, 'cabinets');
      await dev.locator('[data-cab-door="huyue"]').fill('7-001');
      await dev.locator('[data-cab-code="huyue"]').fill('HY001');
      await dev.locator('[data-cab-door="liumingyuan"]').fill('7-002');
      await dev.locator('[data-cab-code="liumingyuan"]').fill('LMY002');
      await dev.locator('[data-cab-door="liwenjing"]').fill('8-001');
      await dev.locator('[data-cab-code="liwenjing"]').fill('LWJ801');
      await dev.locator('#cab-save-all').click();
      await dev.locator('[data-cab-row="liwenjing"] .cabinet-badge').filter({hasText: '8-001'}).waitFor();

      // 2. Huyue logs in, selects huyue + liumingyuan + liwenjing -> 7-001, 7-002, 8-001 auto-derived with 0 manual door typing!
      const hy = await t.page('huyue');
      await t.form(hy, {
        users: ['huyue', 'liumingyuan', 'liwenjing'],
        start: '2026-12-03',
        end: '2026-12-03',
        preset: 0, // 09:30–11:30
        autoDoors: true,
      });
      const chips = await hy.locator('#cf-door-list').innerText();
      assert.ok(chips.includes('7-001') && chips.includes('7-002') && chips.includes('8-001'));
      await t.snap(hy, 'linkage-step2-auto-derived-3-doors');
      const order = await t.submit(hy);
      assert.equal(order.floor, '7-8');
      assert.equal(order.door, '7-001、7-002、8-001');

      // 3. Approve and verify 9-column Excel ledger
      await t.act('wangzhipeng', order, 'approve');
      await t.nav(dev, 'ledger');
      const ledgerXlsx = await t.inspect(await t.download(dev, '#export-all', 'linkage-ledger'));
      assert.deepEqual(ledgerXlsx.rows[1].slice(3, 7), ['7-8', '7-001、7-002、8-001', '会议使用', '胡悦、刘明远、李文静']);

      // 4. Reconcile 7F & 8F hardware logs on 2026-12-03:
      // - 7F admin open on box 1 at 10:10 -> attributed to 胡悦 (covered by morning 09:30-11:30 order!)
      // - 8F admin open on box 1 at 14:10 -> attributed to 李文静 (afternoon 14:10 NOT covered by morning order -> missing!)
      await t.nav(dev, 'reconcile');
      const f7 = path.join(t.dir, '7楼联动记录.csv');
      const f8 = path.join(t.dir, '8楼联动记录.csv');
      await fs.writeFile(f7, [
        '记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜',
        '1,2026-12-03 09:15:00,HY001,胡悦,存,人脸验证,1',
        '2,2026-12-03 10:10:00,,管理员,管理员开,人脸验证,1',
        '3,2026-12-03 11:25:00,HY001,胡悦,存,人脸验证,1',
        '4,2026-12-03 15:05:00,HY001,胡悦,取,人脸验证,1',
      ].join('\n'), 'utf8');
      await fs.writeFile(f8, [
        '记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜',
        '11,2026-12-03 09:10:00,LWJ801,李文静,存,人脸验证,1',
        '12,2026-12-03 14:10:00,,管理员,管理员开,人脸验证,1',
      ].join('\n'), 'utf8');
      await dev.locator('#rec-file-input').setInputFiles([f7, f8]);
      await dev.locator('#rec-analyze').click();
      await dev.locator('[data-rec-detail]').first().waitFor();
      const hyRow = await dev.locator('tr', {hasText: '胡悦'}).innerText();
      const lwjRow = await dev.locator('tr', {hasText: '李文静'}).innerText();
      assert.ok(hyRow.includes('7-001') && hyRow.includes('已审批报备'));
      assert.ok(lwjRow.includes('8-001') && lwjRow.includes('疑似漏提'));
      await t.snap(dev, 'linkage-step4-reconcile-cross-floor-same-box');
    },
  },
  {
    id: 'V41',
    title: '人员与权限楼层下拉自由切换（选7楼后仍完整显示8楼等全部楼层）及重柜保存拦截',
    refs: ['F01', '楼层下拉切换', '一人一柜拦截'],
    async run(t) {
      const admin = await t.page('wangduo');
      await t.nav(admin, 'people');

      // 1. Open 陈思雨, pick 7楼 via dropdown + 001 -> save as 7-001
      await admin.locator('[data-edit-person="chensiyu"]').click();
      await admin.locator('#person-form').waitFor();
      await admin.locator('#person-form [data-floor-toggle]').click();
      const pop = admin.locator('#floor-combo-popover');
      await pop.waitFor({state: 'visible'});
      // All standard floors MUST be visible initially
      for (const fl of ['6', '7', '8', '9', '10']) {
        assert.equal(await pop.locator(`[data-floor-option="${fl}"]`).isVisible(), true);
      }
      await pop.locator('[data-floor-option="7"]').click();
      assert.equal(await admin.locator('#person-floor-input').inputValue(), '7');
      await admin.locator('#person-form [name="door"]').fill('1');
      assert.ok((await admin.locator('#person-cabinet-hint').innerText()).includes('7-001'));
      await admin.locator('#person-form button[type="submit"]').click();
      await admin.locator('#overlay').waitFor({state: 'hidden'});

      // 2. Re-open 陈思雨 (already bound to floor 7!): clicking the floor input OR toggle arrow MUST still list 8楼, 9楼, etc.!
      await admin.locator('[data-edit-person="chensiyu"]').click();
      await admin.locator('#person-form').waitFor();
      assert.equal(await admin.locator('#person-floor-input').inputValue(), '7');
      await admin.locator('#person-floor-input').click();
      await pop.waitFor({state: 'visible'});
      for (const fl of ['6', '7', '8', '9', '10']) {
        assert.equal(await pop.locator(`[data-floor-option="${fl}"]`).isVisible(), true, `选完7楼后下拉应仍展示 ${fl} 楼`);
      }
      await t.snap(admin, 'floor-dropdown-all-floors-visible-after-7-selected');
      // Switch to 8楼 and back to 7楼 via dropdown clicks
      await pop.locator('[data-floor-option="8"]').click();
      assert.equal(await admin.locator('#person-floor-input').inputValue(), '8');
      assert.ok((await admin.locator('#person-cabinet-hint').innerText()).includes('8-001'));
      await admin.locator('#person-form [data-floor-toggle]').click();
      await pop.locator('[data-floor-option="7"]').click();
      assert.equal(await admin.locator('#person-floor-input').inputValue(), '7');
      await admin.locator('#drawer .drawer-head [data-dismiss]').click();
      await admin.locator('#overlay').waitFor({state: 'hidden'});

      // 3. Open 张子涵 and try binding already-occupied 7-001 -> live red conflict hint AND save click MUST be intercepted!
      await admin.locator('[data-edit-person="zhangzihan"]').click();
      await admin.locator('#person-form').waitFor();
      await admin.locator('#person-form [data-floor-toggle]').click();
      await pop.locator('[data-floor-option="7"]').click();
      await admin.locator('#person-form [name="door"]').fill('001');
      const conflictHint = await admin.locator('#person-cabinet-hint').innerText();
      assert.ok(conflictHint.includes('7-001') && conflictHint.includes('陈思雨'));
      await admin.locator('#person-form button[type="submit"]').click();
      // Save intercepted: drawer remains open and #person-error explains the 7-001 conflict
      assert.equal(await admin.locator('#overlay').isVisible(), true);
      const errMsg = await admin.locator('#person-error').innerText();
      assert.ok(errMsg.includes('7-001') && errMsg.includes('陈思雨'));
      await t.snap(admin, 'person-duplicate-cabinet-7-001-intercepted');

      // Switch floor via dropdown from 7楼 to 8楼 (8-001 is free!) -> green hint -> saves cleanly!
      await admin.locator('#person-form [data-floor-toggle]').click();
      await pop.locator('[data-floor-option="8"]').click();
      assert.ok((await admin.locator('#person-cabinet-hint').innerText()).includes('8-001'));
      const [saveOk] = await Promise.all([
        admin.waitForResponse(r => r.request().method() === 'PATCH' && new URL(r.url()).pathname === '/api/v1/people/zhangzihan'),
        admin.locator('#person-form button[type="submit"]').click(),
      ]);
      assert.equal(saveOk.status(), 200);
      await admin.locator('#overlay').waitFor({state: 'hidden'});
    },
  },
];
