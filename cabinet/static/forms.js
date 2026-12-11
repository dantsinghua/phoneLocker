/* Business forms, server-authorized record details, floor-prefixed 1-to-1 doors, and A4 paper preview. */
const CabinetForms = (() => {
  const presets = [
    { name: '上午', take: '09:30', back: '11:30' },
    { name: '下午', take: '13:30', back: '15:00' },
    { name: '全天', take: '09:30', back: '15:00' }
  ];
  const reasons = ['同业来访', '客户接待', '会议使用', '外出办事', '其他'];
  const printable = status => ['auto', 'manual', 'returned'].includes(status);
  const people = () => Store.people.filter(person => person.active);
  const value = id => document.getElementById(id);
  const dateRange = row => row.start === row.end ? row.start : row.start + ' 至 ' + row.end;
  const isProxy = row => row.users.length !== 1 || row.users[0] !== row.by;
  const message = error => error && error.message ? error.message : '操作未完成，请刷新单据后重试。';
  const normFloor = raw => {
    const s = String(raw || '').trim();
    return (s.length > 1 && (s.endsWith('楼') || s.endsWith('层')) && s.slice(0, -1).trim()) ? s.slice(0, -1).trim() : s;
  };
  const floorText = raw => {
    const s = String(raw || '').trim();
    return !s ? '—' : (s.endsWith('楼') ? s : s + ' 楼');
  };
  const padDoor = raw => {
    let s = String(raw || '').trim();
    if (s.length > 1 && (s.endsWith('号') || s.endsWith('柜')) && s.slice(0, -1).trim()) s = s.slice(0, -1).trim();
    if (/^[0-9]+$/.test(s) && Number(s) > 0 && s.length < 3) s = s.padStart(3, '0');
    return s;
  };
  const parseDoorTokens = (rawText, fallbackFloor) => {
    const parts = String(rawText || '').split(/[,，、;；]+/).map(s => s.trim()).filter(Boolean);
    const items = [];
    for (const part of parts) {
      const m = part.match(/^([1-9][0-9]?)\s*(?:[-—]|楼|层)\s*(.+)$/);
      const fl = m ? normFloor(m[1]) : normFloor(fallbackFloor);
      const dr = padDoor(m ? m[2] : part);
      if (dr) {
        items.push({ floor: fl, door: dr, code: fl ? (fl + '-' + dr) : dr });
      }
    }
    return items;
  };

  function personOptions(list, selected) {
    return list.map(person =>
      '<option value="' + esc(person.id) + '"' + (selected === person.id ? ' selected' : '') + '>' +
      esc(person.name + (person.dept ? ' · ' + person.dept : '')) + '</option>'
    ).join('');
  }

  function section(title, hint) {
    return '<div class="cf-section-heading"><h3>' + esc(title) + '</h3>' +
      (hint ? '<span>' + esc(hint) + '</span>' : '') + '</div>';
  }

  async function perform(fn, done, token) {
    try {
      await fn();
      if (panelSequence !== token) return;
      closePanel();
      toast(done);
      await refresh();
    } catch (error) {
      fail(error);
    }
  }

  function openForm() {
    const actor = Store.user;
    const activePeople = people();
    const byId = Object.fromEntries(activePeople.map(p => [p.id, p]));
    const ownerByCab = new Map();
    for (const p of activePeople) {
      if (p.door && p.floor) {
        ownerByCab.set(normFloor(p.floor) + '::' + padDoor(p.door), p);
      }
    }
    const applicants = activePeople.map(p => {
      const tags = [];
      if (p.id === actor.id) tags.push('本人');
      if (p.cabinetDoor) tags.push(p.cabinetDoor);
      else if (p.door) tags.push((p.floor ? p.floor + '-' : '') + padDoor(p.door));
      return '<label class="cf-person"><input type="checkbox" name="users" value="' + esc(p.id) + '"' +
        (p.id === actor.id ? ' checked' : '') + '><span>' + esc(p.name) +
        (tags.length ? '<small>' + esc(tags.join(' · ')) + '</small>' : '') + '</span></label>';
    }).join('');
    const presetButtons = presets.map((p, i) =>
      '<button class="cf-preset" type="button" data-preset="' + i + '" aria-pressed="' + (i === 0) + '">' +
      '<b>' + p.name + '</b><small>' + p.take + '–' + p.back + '</small></button>'
    ).join('');
    const defaultFloor = (actor.floor && normFloor(actor.floor)) || '7';
    const body =
      '<form id="cf-form" class="cf-form" novalidate>' +
        section('申请人与柜位', '发起人　' + actor.name) +
        '<div class="form-grid"><fieldset class="field span2 cf-names"><legend>表内申请人 <span>可多选，自动关联已绑柜门（一人一柜），支持跨楼层合单</span></legend>' +
        '<div class="cf-people">' + applicants + '</div><small>一个设备柜号仅对应一人；同一申请单内所有申请人必须共用同一开柜日期与取还时段。</small></fieldset>' +
        '<div class="field"><label for="cf-floor">当前添加楼层</label><div class="floor-combo" data-floor-combo><input id="cf-floor" name="floor" type="text" autocomplete="off" value="' + esc(defaultFloor) + '" placeholder="点击选择或输入楼层（如 7、8）" required>' +
        '<button type="button" class="floor-combo-btn" data-floor-toggle aria-label="展开全部楼层选项" tabindex="-1">' + icon('down') + '</button></div></div>' +
        '<div class="field cf-door-field"><label for="cf-door">柜门号码 <small>格式如 7-001，支持逗号分隔</small></label><div class="cf-door-entry">' +
        '<input id="cf-door" name="door" type="text" maxlength="128" placeholder="如 001 或 7-001、8-002" autocomplete="off" aria-describedby="cf-door-count">' +
        '<button type="button" id="cf-door-add" class="btn secondary">添加柜门</button></div>' +
        '<div id="cf-door-list" class="cf-door-list" aria-label="已添加的柜门"></div></div></div>' +
        '<p id="cf-door-count" class="cf-door-count" role="status"></p>' +
        section('开柜日期与时段', '') +
        '<div id="cf-multi-period-note" class="cf-multi-banner" hidden></div>' +
        '<div class="cf-daymode" role="group" aria-label="开柜日期范围">' +
        '<button type="button" data-mode="single" aria-pressed="true">单日</button><button type="button" data-mode="range" aria-pressed="false">跨日</button></div>' +
        '<div class="form-grid"><label class="field" for="cf-start"><span id="cf-start-label">开柜日期</span>' +
        '<input id="cf-start" name="start" type="date" required></label>' +
        '<label class="field" id="cf-end-holder" for="cf-end" hidden>开柜结束日<input id="cf-end" name="end" type="date" disabled></label>' +
        '<fieldset class="field span2 cf-times"><legend>取还时段</legend><div class="cf-presets">' + presetButtons + '</div></fieldset>' +
        '<label class="field" for="cf-take">取设备时间<input id="cf-take" name="take" type="time" value="09:30" min="09:30" max="15:00" required></label>' +
        '<label class="field" for="cf-back">还设备时间<input id="cf-back" name="back" type="time" value="11:30" min="09:30" max="15:00" required></label></div>' +
        '<div class="route-note cf-route" id="cf-route" aria-live="polite"></div>' +
        section('原因与办理人', '') +
        '<div class="form-grid"><label class="field span2" for="cf-reason">申请原因<select id="cf-reason" name="reason" required>' +
        '<option value="">请选择原因</option>' + reasons.map(r => '<option>' + r + '</option>').join('') + '</select></label>' +
        '<label class="field span2" id="cf-note-holder" for="cf-note" hidden>其他原因说明 <small>选填</small>' +
        '<textarea id="cf-note" name="note" rows="2" placeholder="补充本次用柜原因"></textarea></label>' +
        '<label class="field" for="cf-approver">审批人<select id="cf-approver" name="approver" required>' +
        '<option value="">请选择一人</option>' + personOptions(activePeople.filter(p => p.approve && p.id !== actor.id)) + '</select></label>' +
        '<label class="field" for="cf-handler">设备管理员（本单经办人）<select id="cf-handler" name="handler" required>' +
        '<option value="">请选择一人</option>' + personOptions(activePeople.filter(p => p.device)) + '</select></label></div>' +
        '<p id="cf-form-error" class="cf-error" role="alert" hidden></p>' +
        '<div class="panel-actions cf-actions"><button type="button" class="btn secondary" id="cf-cancel">取消</button>' +
        '<button type="submit" class="btn primary">提交申请</button></div></form>';

    panel('发起开柜申请', '申请时间按实际需要开柜的日期填写。', body, {
      wide: true,
      onMount(root) {
        window.CabinetFloorCombo?.attach(root);
        const form = value('cf-form');
        const create = Store.writer('/orders');
        const token = panelSequence;
        let range = false;
        const input = name => form.elements.namedItem(name);
        const floorInput = value('cf-floor');
        const doorInput = value('cf-door');
        // Ordered array of {key, floor, door, code, auto, ownerName}
        let doorEntries = [];
        let lastDuplicateCode = '';

        const applicantIds = () => Array.from(form.querySelectorAll('[name="users"]:checked'), el => el.value);
        const entryKey = (fl, dr) => fl + '::' + dr;

        const collectDoorsState = () => {
          const flDefault = normFloor(floorInput.value) || '7';
          const typedItems = parseDoorTokens(doorInput.value, flDefault);
          const merged = [];
          const seen = new Map();
          let duplicate = lastDuplicateCode;
          for (const e of doorEntries) {
            seen.set(e.key, e);
            merged.push({ floor: e.floor, door: e.door, code: e.code, auto: e.auto });
          }
          const typedKeys = new Set();
          for (const t of typedItems) {
            const k = entryKey(t.floor, t.door);
            if (typedKeys.has(k)) {
              duplicate = duplicate || t.code;
              continue;
            }
            typedKeys.add(k);
            const existing = seen.get(k);
            if (existing) {
              if (!existing.auto) duplicate = duplicate || t.code;
            } else {
              seen.set(k, t);
              merged.push({ floor: t.floor, door: t.door, code: t.code, auto: false });
            }
          }
          return { items: merged, duplicate };
        };

        const updateMultiPeriodBanner = () => {
          const ids = applicantIds();
          const banner = value('cf-multi-period-note');
          if (ids.length <= 1) {
            banner.hidden = true;
            banner.textContent = '';
            return;
          }
          const st = input('start').value;
          const en = range ? input('end').value : st;
          const tk = input('take').value || '—';
          const bk = input('back').value || '—';
          const dLabel = st ? (st === en || !en ? st : (st + ' 至 ' + en)) : '待选日期';
          banner.hidden = false;
          banner.textContent = '多人合单同段核验：当前已选 ' + ids.length + ' 名申请人，将统一共用同一开柜时段（' + dLabel + ' ' + tk + '–' + bk + '）；不同取还时段的人员请拆分为多笔申请。';
        };

        const updateCount = (notice = '') => {
          const ids = applicantIds();
          const peopleCount = ids.length;
          const { items, duplicate } = collectDoorsState();
          const doorCount = items.length;
          const floors = Array.from(new Set(items.map(i => i.floor).filter(Boolean)));
          const floorSummary = floors.length ? ('涉及楼层：' + floors.join('-') + ' 楼 · ') : '';
          const codesPreview = items.length ? ('（' + items.slice(0, 6).map(i => i.code).join('、') + (items.length > 6 ? '…' : '') + '）') : '';
          const el = value('cf-door-count');
          let ownerConflict = '';
          for (const it of items) {
            const owner = ownerByCab.get(entryKey(it.floor, it.door));
            if (owner && !ids.includes(owner.id)) {
              ownerConflict = '柜门 ' + it.code + ' 已绑定给 ' + owner.name + '，他人不可占用。';
              break;
            }
          }
          const mismatch = Boolean(duplicate || ownerConflict || (peopleCount > 0 && doorCount > 0 && peopleCount !== doorCount));
          el.classList.toggle('mismatch', mismatch);
          let extra = '';
          if (duplicate) extra = '柜门 ' + duplicate + ' 重复，一个设备柜号只能对应一人。';
          else if (ownerConflict) extra = ownerConflict;
          else if (peopleCount > 0 && doorCount > 0 && peopleCount !== doorCount) extra = '一人一柜：申请人与柜门数量须一一相等。';
          el.textContent = floorSummary + '已选 ' + peopleCount + ' 位申请人，对应 ' + doorCount + ' 个柜门' + codesPreview + '。' +
            (extra ? ' ' + extra : '') + (notice ? ' ' + notice : '');
          updateMultiPeriodBanner();
        };

        const drawDoors = () => {
          value('cf-door-list').innerHTML = doorEntries.map(item => {
            const label = item.code + (item.auto && item.ownerName ? (' · ' + item.ownerName) : '');
            if (item.auto) {
              return '<span class="cf-door-chip locked" title="已从人员柜门映射自动带出">' + esc(label) + '</span>';
            }
            return '<button type="button" class="cf-door-chip" data-remove-door="' + esc(item.key) +
              '" aria-label="移除柜门 ' + esc(item.code) + '">' + esc(label) + ' <span aria-hidden="true">×</span></button>';
          }).join('');
        };

        const addDoor = () => {
          const raw = doorInput.value.trim();
          const fl = normFloor(floorInput.value);
          if (!fl && !/^([1-9][0-9]?)\s*(?:[-—]|楼|层)/.test(raw)) { floorInput.focus(); return; }
          if (!raw) { doorInput.focus(); return; }
          const parsed = parseDoorTokens(raw, fl);
          if (!parsed.length) { doorInput.focus(); return; }
          let repeated = '';
          for (const item of parsed) {
            if (!item.floor) { floorInput.focus(); return; }
            const k = entryKey(item.floor, item.door);
            const found = doorEntries.find(e => e.key === k);
            if (found) {
              if (!found.auto) repeated = repeated || item.code;
              continue;
            }
            if (doorEntries.length >= 100) { updateCount('每单最多 100 个柜门。'); return; }
            doorEntries.push({ key: k, floor: item.floor, door: item.door, code: item.code, auto: false, ownerName: '' });
          }
          lastDuplicateCode = repeated;
          doorInput.value = '';
          drawDoors();
          updateCount(repeated ? ('柜门 ' + repeated + ' 已存在，不可重复分配给多人。') : '');
          doorInput.focus();
        };

        const syncApplicantsToDoors = () => {
          lastDuplicateCode = '';
          const ids = applicantIds();
          const selectedPeople = ids.map(id => byId[id]).filter(Boolean);
          const boundPeople = selectedPeople.filter(p => p.door && p.floor);
          const manual = doorEntries.filter(e => !e.auto);
          const next = [];
          for (const p of boundPeople) {
            const fl = normFloor(p.floor);
            const dr = padDoor(p.door);
            const k = entryKey(fl, dr);
            const code = fl + '-' + dr;
            if (!next.some(e => e.key === k)) {
              next.push({ key: k, floor: fl, door: dr, code, auto: true, ownerName: p.name });
            }
          }
          for (const m of manual) {
            if (!next.some(e => e.key === m.key)) next.push(m);
          }
          doorEntries = next;
          if (boundPeople.length && boundPeople[0].floor) {
            floorInput.value = normFloor(boundPeople[0].floor) || floorInput.value;
          }
          drawDoors();
          updateCount();
        };

        value('cf-door-add').onclick = addDoor;
        doorInput.oninput = () => { lastDuplicateCode = ''; updateCount(); };
        floorInput.oninput = () => { lastDuplicateCode = ''; updateCount(); };
        doorInput.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); addDoor(); } };
        value('cf-door-list').onclick = e => {
          const chip = e.target.closest('[data-remove-door]');
          if (chip) {
            lastDuplicateCode = '';
            doorEntries = doorEntries.filter(item => item.key !== chip.dataset.removeDoor);
            drawDoors();
            updateCount();
            doorInput.focus();
          }
        };
        form.querySelector('.cf-people').onchange = syncApplicantsToDoors;
        syncApplicantsToDoors();

        const updateRoute = () => {
          const take = input('take').value;
          const back = input('back').value;
          const valid = v => /^\d{2}:\d{2}$/.test(v) && v >= '09:30' && v <= '15:00';
          form.querySelectorAll('[data-preset]').forEach(btn => {
            const p = presets[Number(btn.dataset.preset)];
            btn.setAttribute('aria-pressed', String(take === p.take && back === p.back));
          });
          const box = value('cf-route');
          if (!valid(take) || !valid(back)) {
            box.dataset.route = 'error';
            box.innerHTML = '<b>请核对取还时分</b><span>两项时间均须在 09:30–15:00 范围内。</span>';
          } else if (back <= take) {
            box.dataset.route = 'error';
            box.innerHTML = '<b>请核对取还时分</b><span>还设备时间必须晚于取设备时间。</span>';
          } else if (Store.route(take, back) === 'auto') {
            box.dataset.route = 'auto';
            box.innerHTML = '<b>标准时段 · 免交存</b><span>审批同意后自动办结，无需设备经办人确认。</span>';
          } else {
            box.dataset.route = 'manual';
            box.innerHTML = '<b>临时取还 · 人工办理</b><span>审批同意后派给设备经办人，最终实际归还后确认一次。</span>';
          }
          updateMultiPeriodBanner();
        };

        form.querySelectorAll('[data-mode]').forEach(btn => btn.addEventListener('click', () => {
          range = btn.dataset.mode === 'range';
          form.querySelectorAll('[data-mode]').forEach(el => el.setAttribute('aria-pressed', String(el === btn)));
          value('cf-start-label').textContent = range ? '开柜开始日' : '开柜日期';
          value('cf-end-holder').hidden = !range;
          input('end').disabled = !range;
          input('end').required = range;
          if (range && input('end').value < input('start').value) input('end').value = input('start').value;
          updateMultiPeriodBanner();
        }));
        form.querySelectorAll('[data-preset]').forEach(btn => btn.addEventListener('click', () => {
          const p = presets[Number(btn.dataset.preset)];
          input('take').value = p.take;
          input('back').value = p.back;
          updateRoute();
        }));
        input('start').addEventListener('change', () => {
          if (!range) input('end').value = input('start').value;
          updateMultiPeriodBanner();
        });
        input('end').addEventListener('change', updateMultiPeriodBanner);
        ['take', 'back'].forEach(k => input(k).addEventListener('input', updateRoute));
        input('reason').addEventListener('change', () => { value('cf-note-holder').hidden = input('reason').value !== '其他'; });
        value('cf-cancel').addEventListener('click', closePanel);

        form.addEventListener('submit', async e => {
          e.preventDefault();
          const submit = form.querySelector('[type="submit"]');
          if (submit.disabled) return;
          const selected = applicantIds();
          const { items, duplicate } = collectDoorsState();
          const invalid = form.querySelector(':invalid');
          const err = value('cf-form-error');
          const failForm = (txt, field) => {
            err.textContent = txt; err.hidden = false;
            if (field) field.focus();
          };
          if (!selected.length) { failForm('请至少选择一位表内申请人。', form.querySelector('[name="users"]')); return; }
          if (!normFloor(floorInput.value) && !items.length) { failForm('请填写保管柜楼层。', floorInput); return; }
          if (!items.length) { failForm('请填写与申请人对应的设备柜门号码。', doorInput); return; }
          if (items.some(i => !i.floor)) { failForm('请填写保管柜楼层，或按 7-001 格式输入带楼层的柜门号码。', floorInput); return; }
          if (duplicate) { failForm('同一设备柜门（' + duplicate + '）不能重复选择或对应多名申请人（一人一柜）。', doorInput); return; }
          if (items.length > 100) { failForm('每单最多 100 个柜门。', doorInput); return; }
          if (items.length !== selected.length) {
            failForm('一个设备柜号对应一人：已选 ' + selected.length + ' 位申请人，须提供 ' + selected.length + ' 个互不相同的设备柜门（当前为 ' + items.length + ' 个）。', doorInput);
            return;
          }
          for (const it of items) {
            const owner = ownerByCab.get(entryKey(it.floor, it.door));
            if (owner && !selected.includes(owner.id)) {
              failForm('设备柜门 ' + it.code + ' 已绑定给 ' + owner.name + '，其他申请人不能申请开启该柜门。', doorInput);
              return;
            }
          }
          for (const uid of selected) {
            const p = byId[uid];
            if (p && p.door && p.floor) {
              const pfl = normFloor(p.floor), pdr = padDoor(p.door);
              if (!items.some(it => it.floor === pfl && it.door === pdr)) {
                failForm('申请人 ' + p.name + ' 已绑定设备柜门 ' + pfl + '-' + pdr + '，申请柜门须与映射一致。', doorInput);
                return;
              }
            }
          }
          if (invalid) {
            const fieldNames = { floor: '保管柜楼层', door: '柜门号码', start: '开柜日期', end: '开柜结束日', take: '取设备时间', back: '还设备时间', reason: '申请原因', approver: '审批人', handler: '设备管理员' };
            const isTime = invalid.name === 'take' || invalid.name === 'back';
            failForm(isTime ? '取、还设备时间都须在 09:30–15:00 之间。' : '请填写或选择' + (fieldNames[invalid.name] || '必填项') + '。', invalid);
            return;
          }
          if (range && input('end').value < input('start').value) { failForm('开柜结束日须等于或晚于开始日。', input('end')); return; }
          if (input('back').value <= input('take').value) { failForm('还设备时间必须晚于取设备时间。', input('back')); return; }

          const distinctFloors = Array.from(new Set(items.map(i => i.floor)));
          const body = {
            users: selected,
            start: input('start').value,
            end: range ? input('end').value : input('start').value,
            take: input('take').value,
            back: input('back').value,
            floor: distinctFloors.join('-'),
            doorItems: items.map(i => ({ floor: i.floor, door: i.door })),
            approver: input('approver').value,
            handler: input('handler').value,
            reason: input('reason').value,
            note: input('reason').value === '其他' ? input('note').value.trim() : ''
          };

          if (token !== panelSequence || submit.disabled) return;
          submit.disabled = true; err.hidden = true;
          try {
            const row = await create(body);
            if (token !== panelSequence) return;
            closePanel();
            toast(row?.id ? row.id + ' 已提交审批。' : '申请已提交审批。');
            await refresh();
          } catch (error) {
            if (token === panelSequence && !error.obsolete) failForm(message(error));
          } finally { submit.disabled = false; }
        });
        updateRoute();
      }
    });
  }

  function fact(label, val) {
    return '<div class="kv"><dt>' + esc(label) + '</dt><dd>' + esc(val || '—') + '</dd></div>';
  }
  function trail(row) {
    const approved = ['manual', 'auto', 'returned'].includes(row.status);
    const denied = row.status === 'rejected';
    const steps = [
      ['done', '申请已提交', orderName(row, 'by') + ' 发起申请'],
      [approved || denied ? 'done' : 'current', denied ? '审批已驳回' : approved ? '审批已同意' : '等待审批', orderName(row, 'approver') + (denied ? ' · ' + row.reject : '')]
    ];
    if (row.status === 'auto') steps.push(['done', '自动办结', '标准时段免交存，没有实物取还登记。']);
    if (row.status === 'manual') steps.push(['current', '待最终归还确认', orderName(row, 'handler') + ' 办理，归还后确认一次（已获批可导出审批单）。']);
    if (row.status === 'returned') steps.push(['done', '最终归还已确认', orderName(row, 'closedBy') + ' 已登记完成。']);
    return '<ol class="cf-trail">' + steps.map(([state, title, sub]) =>
      '<li class="' + state + '"><b>' + esc(title) + '</b><span>' + esc(sub) + '</span></li>').join('') + '</ol>';
  }

  function handlersMarkup(id) {
    const opts = personOptions(people().filter(p => p.device && p.id !== id));
    if (!opts) return '';
    return '<details class="cf-details"><summary>更换本单设备经办人</summary>' +
      '<label class="field" for="cf-new-handler">新经办人<select id="cf-new-handler"><option value="">请选择</option>' + opts + '</select></label>' +
      '<p class="subtle">仅修改本单经办字段，保留当前办理状态。</p>' +
      '<button class="btn secondary" type="button" data-cf-action="reassign">保存经办人</button></details>';
  }

  async function openRecord(id, view) {
    let row;
    panel('正在读取单据', id, '<p role="status" class="panel-loading">正在核对单据信息…</p>');
    const token = panelSequence;
    try {
      row = await Store.get(id, view);
      if (token !== panelSequence) return;
      if (!row) throw Error('这笔单据当前不可查看。');
    } catch (error) {
      if (token !== panelSequence) return;
      closePanel();
      fail(error); return;
    }
    const actor = Store.user.id;
    const pending = row.status === 'pending';
    const manual = row.status === 'manual';
    const isInitiator = row.by === actor;
    const button = (key, label, cls) => '<button type="button" class="btn ' + cls + '" data-cf-action="' + key + '">' + esc(label) + '</button>';
    const actions = [];
    if (pending && view === 'mine' && isInitiator) actions.push(button('withdraw', '取回并删除', 'danger'));
    if (pending && view === 'approval' && row.approver === actor) {
      actions.push(button('reject-open', '驳回', 'secondary'), button('approve', '同意申请', 'primary'));
    }
    if (manual && view === 'device' && row.handler === actor) actions.push(button('return', '归还后确认完成', 'primary'));
    if (row.status === 'rejected' && ((view === 'mine' && isInitiator) || (view === 'proxy' && Store.user.admin && isProxy(row)))) {
      actions.push(button('delete', '删除驳回件', 'danger'));
    }
    if (printable(row.status)) {
      actions.push(
        button('download-pdf', '下载 PDF', 'primary'),
        button('download', '下载 Word', 'secondary'),
        button('paper', '预览纸质审批单', 'secondary')
      );
    }
    const canReassign = (view === 'mine' && isInitiator || (view === 'proxy' && Store.user.admin)) && printable(row.status);
    const path = Store.route(row.take, row.back) === 'auto' ? '标准时段 · 免交存' : '临时取还 · 最终归还确认一次';
    let body = '<div class="cf-record">';
    body += '<div class="cf-idline"><span class="cf-number">' + esc(row.id) + '</span>' + statusBadge(row.status) + '</div>';
    body += '<div class="cf-highlight"><span>开柜日期</span><strong>' + esc(dateRange(row)) + '</strong>' +
      '<p>' + esc(row.take + ' – ' + row.back) + ' <i></i> ' + esc(path) + '</p></div>' +
      section('申请内容', '') + '<dl class="kv-grid cf-kv">' +
      fact('发起人', orderName(row, 'by')) + fact('表内申请人', orderName(row, 'users')) +
      fact('保管柜楼层', floorText(row.floor)) + fact('柜门号码', row.door) +
      fact('申请原因', row.reason) + (row.note ? fact('补充说明', row.note) : '') +
      fact('审批人', orderName(row, 'approver')) + fact('设备经办人', orderName(row, 'handler')) +
      '</dl>' + section('办理进度', '') + trail(row);
    if (canReassign) body += handlersMarkup(row.handler);
    if (pending && view === 'approval') {
      body += '<div id="cf-reject-area" class="cf-reject" hidden><label class="field" for="cf-reject-note">驳回意见' +
        '<textarea id="cf-reject-note" rows="3" placeholder="请说明退回原因" required></textarea></label>' +
        '<div class="cf-actions"><button type="button" class="btn secondary" data-cf-action="reject-cancel">取消驳回</button>' +
        button('reject', '确认驳回', 'danger') + '</div></div>';
    }
    body += '<p class="cf-error" id="cf-record-error" role="alert" hidden></p>';
    if (actions.length) body += '<div class="panel-actions cf-actions" id="cf-record-actions">' + actions.join('') + '</div>';
    body += '</div>';
    panel('申请详情', row.id, body, {
      onMount() {
        const token = panelSequence;
        const write = Store.writer('/orders/' + encodeURIComponent(id) + '/actions');
        let writing = false;
        const err = msg => { const el = value('cf-record-error'); el.textContent = msg; el.hidden = false; };
        const bind = (key, fn) => { const el = document.querySelector('[data-cf-action="' + key + '"]'); if (el) el.addEventListener('click', fn); };
        bind('paper', () => run(() => showPaper([id], view)));
        bind('download-pdf', () => run(() => Store.papers([id], view, '', 'pdf')));
        bind('download', () => run(() => Store.papers([id], view, '', 'docx')));
        const confirm = (action, title, prompt, done, arg) => confirmAction(title, prompt, async () => {
          if (writing || panelSequence !== token) return;
          writing = true;
          const body = { action, version: row.version };
          if (action === 'reject') body.note = arg;
          if (action === 'reassign') body.handler = arg;
          try { await perform(() => write(body), done, token); } finally { writing = false; }
        });
        bind('approve', () => confirm('approve', '同意这笔申请？', id + ' · ' + (Store.route(row.take, row.back) === 'auto' ? '同意后本单自动办结。' : '同意后即可生成审批单，并交给指定经办人跟进归还。'), '审批已同意。'));
        bind('withdraw', () => confirm('withdraw', '取回并删除申请？', id + ' 即将从申请记录及审批待办中移除。', '申请已取回并删除。'));
        bind('return', () => confirm('return', '设备已全部实际归还？', id + ' 将登记完成一次并关闭本单待办。', '最终归还已确认。'));
        bind('delete', () => confirm('delete', '删除这笔驳回件？', id + ' 将从当前业务记录中移除。', '驳回件已删除。'));
        bind('reassign', () => {
          const replacement = value('cf-new-handler').value;
          if (!replacement) { err('请选择新设备经办人。'); value('cf-new-handler').focus(); return; }
          confirm('reassign', '更换本单设备经办人？', id + ' 将交给' + Store.name(replacement) + '办理，单据状态保持不变。', '本单设备经办人已更新。', replacement);
        });
        bind('reject-open', () => {
          value('cf-reject-area').hidden = false;
          value('cf-record-actions').hidden = true;
          value('cf-reject-note').focus();
        });
        bind('reject-cancel', () => {
          value('cf-reject-area').hidden = true;
          value('cf-record-actions').hidden = false;
          value('cf-record-error').hidden = true;
          document.querySelector('[data-cf-action="reject-open"]').focus();
        });
        bind('reject', () => {
          const note = value('cf-reject-note').value.trim();
          if (!note) { err('请填写驳回意见。'); value('cf-reject-note').focus(); return; }
          confirm('reject', '提交驳回意见？', id + ' 将退回，驳回理由随结果送达。', '申请已驳回。', note);
        });
      }
    });
  }

  function paperCard(row) {
    return '<article class="cf-paper-page"><div class="cf-watermark" aria-hidden="true">已审批</div>' +
      '<h2>临时开柜审批表</h2>' +
      '<table class="cf-paper-table"><colgroup><col><col><col><col></colgroup><tbody>' +
      '<tr><th>申请时间：</th><td colspan="3">' + esc(dateRange(row).replaceAll('-', '/')) + '</td></tr>' +
      '<tr><th>申请人：</th><td colspan="3">' + esc(orderName(row, 'users')) + '</td></tr>' +
      '<tr><th>保管柜楼层：</th><td>' + esc(floorText(row.floor)) + '</td><th>柜门号码：</th><td>' + esc(row.door) + '</td></tr>' +
      '<tr><th>取设备时间：</th><td>' + esc(row.take) + '</td><th>还设备时间：</th><td>' + esc(row.back) + '</td></tr>' +
      '<tr><td colspan="4" class="cf-paper-reason"><span>申请原因：</span>' + esc(row.reason + (row.note ? ' · ' + row.note : '')) + '</td></tr>' +
      '<tr><th>申请人签字：</th><td>' + esc(orderName(row, 'users')) + '</td><th>部门负责人签字：</th><td>' + esc(orderName(row, 'approver')) + '</td></tr>' +
      '<tr><th>通讯设备管理员：</th><td colspan="3">' + esc(orderName(row, 'handler')) + '</td></tr>' +
      '</tbody></table></article>';
  }

  async function showPaper(ids, view) {
    const keys = Array.from(new Set(Array.isArray(ids) ? ids : [ids]));
    let rows;
    const collect = async () => {
      if (!keys.length) throw Error('请选择已审批同意的申请。');
      const output = [];
      for (let i = 0; i < keys.length; i += 8) {
        const batch = await Promise.all(keys.slice(i, i + 8).map(id => Store.get(id, view)));
        for (const r of batch) {
          if (!r || !printable(r.status)) throw Error('所选申请包含尚未获批同意的记录。');
          output.push(r);
        }
      }
      return output;
    };
    panel('正在读取审批单', '纸单预览', '<p role="status" class="panel-loading">正在生成审批单预览…</p>');
    const loading = panelSequence;
    try { rows = await collect(); } catch (error) {
      if (panelSequence !== loading) return;
      closePanel();
      throw error;
    }
    if (panelSequence !== loading) return;
    const root = value('print-root');
    if (!root) { toast('未找到打印区域。'); return; }
    const cleanup = () => { root.replaceChildren(); };
    const stateDesc = s => s === 'auto' ? '标准时段免交存' : (s === 'returned' ? '最终归还已确认' : '已审批同意 · 待归还');
    const content =
      '<div class="cf-paper-preview"><p class="cf-paper-disclosure">签字栏按单据记录打印姓名，支持导出 PDF 或 Word 格式。</p>' +
      rows.map(row => '<div class="cf-preview-sheet"><p class="cf-paper-code">' + esc(row.id) + ' · ' +
        stateDesc(row.status) + '</p>' + paperCard(row) + '</div>').join('') + '</div>' +
      '<div class="panel-actions cf-actions"><button type="button" class="btn secondary" id="cf-paper-back">返回</button>' +
      '<button type="button" class="btn secondary" id="cf-download-pdf">' + (keys.length === 1 ? '下载 PDF' : '下载 PDF 压缩包') + '</button>' +
      '<button type="button" class="btn secondary" id="cf-download">' + (keys.length === 1 ? '下载 Word' : '下载 Word 压缩包') + '</button>' +
      '<button type="button" class="btn primary" id="cf-print">打印 ' + rows.length + ' 份</button></div>';
    panel('审批单预览', rows.length + ' 笔已审批同意申请', content, {
      wide: true,
      onMount() {
        const token = panelSequence;
        value('cf-paper-back').addEventListener('click', () => {
          cleanup();
          if (keys.length === 1) run(() => openRecord(keys[0], view));
          else closePanel();
        });
        value('cf-download-pdf').addEventListener('click', () => run(() => downloadPapers(keys, view, 'pdf')));
        value('cf-download').addEventListener('click', () => run(() => downloadPapers(keys, view, 'docx')));
        value('cf-print').addEventListener('click', () => run(async () => {
          const fresh = await collect(); if (panelSequence !== token) return;
          root.innerHTML = fresh.map(paperCard).join('');
          window.addEventListener('afterprint', cleanup, { once: true });
          window.print();
        }));
      },
      onClose: cleanup
    });
  }
  return { openForm, openRecord, showPaper };
})();
function openForm() { return CabinetForms.openForm(); }
function openRecord(id, view) { return CabinetForms.openRecord(id, view); }
function showPaper(ids, view) { return CabinetForms.showPaper(ids, view); }
