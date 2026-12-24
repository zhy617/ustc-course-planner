/* 科大选课助手 · 交互逻辑（Linear/Notion 极简工作台 + 莫兰迪色系课表 + 无侵入好友叠加） */

(() => {
  const dataEl = document.getElementById("planner-data");
  if (!dataEl) return;
  const STATE = JSON.parse(dataEl.textContent || "{}");
  const PLAN_ID = STATE.planId;
  const ACTIVE_MEMBER_ID = STATE.activeMemberId;

  const DAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
  const PERIOD_TIMES = [
    "07:50", "08:40", "09:45", "10:35", "11:25",
    "14:00", "14:50", "15:55", "16:45", "17:35",
    "19:30", "20:20", "21:10",
  ];

  let currentWeek = "ALL";
  let showFriendOverlay = true;
  let hoveredSectionId = null;

  function showToast(msg) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function hashMorandiIndex(key) {
    let h = 0;
    const str = String(key || "");
    for (let i = 0; i < str.length; i++) {
      h = ((h << 5) - h + str.charCodeAt(i)) | 0;
    }
    return Math.abs(h) % 8;
  }

  function formatWeeksCompact(weeks) {
    if (!Array.isArray(weeks) || !weeks.length) return "";
    const sorted = [...new Set(weeks.map(Number))].sort((a, b) => a - b);
    const ranges = [];
    let s = sorted[0], e = sorted[0];
    for (let i = 1; i < sorted.length; i++) {
      if (sorted[i] === e + 1) {
        e = sorted[i];
      } else {
        ranges.push(s === e ? `${s}` : `${s}-${e}`);
        s = e = sorted[i];
      }
    }
    ranges.push(s === e ? `${s}` : `${s}-${e}`);
    return `${ranges.join(",")}周`;
  }

  function weekMatches(weeks) {
    if (currentWeek === "ALL") return true;
    if (!Array.isArray(weeks) || !weeks.length) return true;
    return weeks.includes(Number(currentWeek));
  }

  function getActiveMember() {
    return (STATE.members || []).find((m) => m.member_id === ACTIVE_MEMBER_ID) || (STATE.members || [])[0];
  }

  function getOtherMembers() {
    return (STATE.members || []).filter((m) => m.member_id !== ACTIVE_MEMBER_ID);
  }

  function meetingsOverlap(m1, m2) {
    if (Number(m1.weekday) !== Number(m2.weekday)) return false;
    const pOverlap = Math.max(Number(m1.start_period), Number(m2.start_period)) <=
                     Math.min(Number(m1.end_period), Number(m2.end_period));
    if (!pOverlap) return false;
    const w1 = new Set((m1.weeks || []).map(Number));
    const w2 = (m2.weeks || []).map(Number);
    if (!w1.size || !w2.length) return true;
    return w2.some((w) => w1.has(w));
  }

  function previewHasConflict(sec) {
    const me = getActiveMember();
    if (!me) return false;
    const meetings = sec.meetings || [];
    for (const lk of me.locked_sections || []) {
      if (lk.section_id === sec.section_id) continue;
      for (const m1 of meetings) {
        for (const m2 of lk.meetings || []) {
          if (meetingsOverlap(m1, m2)) return true;
        }
      }
    }
    for (const bs of me.busy_slots || []) {
      if (!bs.hard) continue;
      for (const m1 of meetings) {
        if (meetingsOverlap(m1, bs)) return true;
      }
    }
    return false;
  }

  function mergeSameSlotMeetings(meetings) {
    const map = new Map();
    for (const m of meetings || []) {
      if (!weekMatches(m.weeks)) continue;
      const key = `${m.weekday}-${m.start_period}-${m.end_period}`;
      if (!map.has(key)) {
        map.set(key, {
          weekday: Number(m.weekday),
          start_period: Number(m.start_period),
          end_period: Number(m.end_period),
          weeks: new Set((m.weeks || []).map(Number)),
          rooms: new Set([m.room || m.location].filter(Boolean)),
        });
      } else {
        const cur = map.get(key);
        (m.weeks || []).forEach((w) => cur.weeks.add(Number(w)));
        if (m.room || m.location) cur.rooms.add(m.room || m.location);
      }
    }
    return [...map.values()].map((v) => ({
      weekday: v.weekday,
      start_period: v.start_period,
      end_period: v.end_period,
      weeks: [...v.weeks].sort((a, b) => a - b),
      room: [...v.rooms].join("/"),
    }));
  }

  function renderTimetable() {
    const grid = document.getElementById("timetable-grid");
    if (!grid) return;
    grid.innerHTML = "";

    // Header row
    const corner = document.createElement("div");
    corner.className = "tt-corner";
    corner.textContent = "节次";
    corner.style.gridColumn = "1";
    corner.style.gridRow = "1";
    grid.appendChild(corner);

    DAYS.forEach((day, idx) => {
      const h = document.createElement("div");
      h.className = "tt-day-head";
      h.textContent = day;
      h.style.gridColumn = String(idx + 2);
      h.style.gridRow = "1";
      grid.appendChild(h);
    });

    // Period headers & background cells
    for (let p = 1; p <= 13; p++) {
      const ph = document.createElement("div");
      ph.className = "tt-period-head tabular";
      ph.style.gridColumn = "1";
      ph.style.gridRow = String(p + 1);
      ph.innerHTML = `<span class="tt-period-num">${p}</span><span class="tt-period-time">${PERIOD_TIMES[p - 1]}</span>`;
      grid.appendChild(ph);

      for (let d = 1; d <= 7; d++) {
        const cell = document.createElement("div");
        cell.className = "tt-cell" + (p === 5 || p === 10 ? " period-break" : "");
        cell.style.gridColumn = String(d + 1);
        cell.style.gridRow = String(p + 1);
        grid.appendChild(cell);
      }
    }

    const me = getActiveMember();
    if (!me) return;

    // 1. Optional friend overlay (non-intrusive translucent diagonal stripes)
    if (showFriendOverlay) {
      for (const friend of getOtherMembers()) {
        for (const lk of friend.locked_sections || []) {
          for (const m of mergeSameSlotMeetings(lk.meetings)) {
            const block = document.createElement("div");
            block.className = "tt-block tt-friend-overlay";
            block.style.gridColumn = String(Number(m.weekday) + 1);
            block.style.gridRow = `${Number(m.start_period) + 1} / ${Number(m.end_period) + 2}`;
            block.innerHTML = `<div class="tt-block-title">${friend.nickname} · ${lk.course_name}</div>
                               <div class="tt-block-sub tabular">${formatWeeksCompact(m.weeks)}</div>`;
            grid.appendChild(block);
          }
        }
        for (const bs of friend.busy_slots || []) {
          if (!weekMatches(bs.weeks)) continue;
          const block = document.createElement("div");
          block.className = "tt-block tt-friend-overlay";
          block.style.gridColumn = String(Number(bs.weekday) + 1);
          block.style.gridRow = `${Number(bs.start_period) + 1} / ${Number(bs.end_period) + 2}`;
          block.innerHTML = `<div class="tt-block-title">${friend.nickname} · ${bs.label}</div>`;
          grid.appendChild(block);
        }
      }
    }

    // 2. Personal busy slots
    for (const bs of me.busy_slots || []) {
      if (!weekMatches(bs.weeks)) continue;
      const block = document.createElement("div");
      block.className = "tt-block tt-busy";
      block.style.gridColumn = String(Number(bs.weekday) + 1);
      block.style.gridRow = `${Number(bs.start_period) + 1} / ${Number(bs.end_period) + 2}`;
      block.innerHTML = `<div class="tt-block-title">${bs.label}</div>
                         <div class="tt-block-sub">${bs.hard ? "硬占位" : "软提醒"}</div>`;
      grid.appendChild(block);
    }

    // 3. Selected courses (Soft Morandi palette + 1-click × remove)
    for (const lk of me.locked_sections || []) {
      const hue = hashMorandiIndex(lk.course_code || lk.section_id);
      for (const m of mergeSameSlotMeetings(lk.meetings)) {
        const block = document.createElement("div");
        block.className = `tt-block morandi-${hue}`;
        block.style.gridColumn = String(Number(m.weekday) + 1);
        block.style.gridRow = `${Number(m.start_period) + 1} / ${Number(m.end_period) + 2}`;

        const subParts = [formatWeeksCompact(m.weeks), m.room || m.location || ""].filter(Boolean);
        block.innerHTML = `
          <div class="tt-block-title">${lk.course_name}</div>
          <div class="tt-block-sub mono">${lk.section_id}</div>
          <div class="tt-block-sub tabular">${subParts.join(" · ")}</div>
        `;
        const rmBtn = document.createElement("button");
        rmBtn.type = "button";
        rmBtn.className = "tt-block-rm";
        rmBtn.title = `退选 ${lk.course_name}`;
        rmBtn.textContent = "×";
        rmBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          window.plannerApp.toggleLock(lk.section_id);
        });
        block.appendChild(rmBtn);
        grid.appendChild(block);
      }
    }

    // 4. Hover ghost preview
    if (hoveredSectionId && STATE.candidatesById && STATE.candidatesById[hoveredSectionId]) {
      const sec = STATE.candidatesById[hoveredSectionId];
      const alreadyLocked = (me.locked_sections || []).some((l) => l.section_id === sec.section_id);
      if (!alreadyLocked) {
        const isConflict = previewHasConflict(sec);
        for (const m of mergeSameSlotMeetings(sec.meetings)) {
          const ghost = document.createElement("div");
          ghost.className = `tt-block ${isConflict ? "tt-preview-conflict" : "tt-preview"}`;
          ghost.style.gridColumn = String(Number(m.weekday) + 1);
          ghost.style.gridRow = `${Number(m.start_period) + 1} / ${Number(m.end_period) + 2}`;
          ghost.innerHTML = `<div class="tt-block-title">${sec.course_name}</div>
                             <div class="tt-block-sub">${isConflict ? "时段冲突" : "预览落位"}</div>`;
          grid.appendChild(ghost);
        }
      }
    }
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || `请求失败 (${resp.status})`);
    }
    return data;
  }

  window.plannerApp = {
    async toggleLock(sectionId) {
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/locks/toggle`, {
          method: "POST",
          body: JSON.stringify({ section_id: sectionId, expected_version: STATE.scheduleVersion }),
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    async toggleCompleted(courseCode, courseName, credits) {
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/completed/toggle`, {
          method: "POST",
          body: JSON.stringify({ course_code: courseCode, course_name: courseName, credits }),
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    async changeTemplate(templateId) {
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/template`, {
          method: "POST",
          body: JSON.stringify({ rule_template_id: templateId || null }),
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    async saveRuleOverrides() {
      const cards = document.querySelectorAll("#audit-rules-list .audit-card");
      for (const input of document.querySelectorAll("#audit-rules-list .override-input")) {
        if (!input.reportValidity()) return;
      }
      const overrides = [];
      cards.forEach((card) => {
        const ruleId = card.dataset.ruleId;
        const entry = { rule_id: ruleId };
        let changed = false;
        card.querySelectorAll(".override-input").forEach((inp) => {
          const field = inp.dataset.field;
          const val = inp.value.trim();
          const defVal = String(inp.dataset.default || "");
          if (val !== "" && Number(val) !== Number(defVal)) {
            entry[field] = Number(val);
            changed = true;
          }
        });
        if (changed) overrides.push(entry);
      });
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/rule-overrides`, {
          method: "POST",
          body: JSON.stringify({ rule_overrides: overrides }),
        });
        showToast("已保存学分门槛微调");
        setTimeout(() => window.location.reload(), 300);
      } catch (err) {
        showToast(err.message);
      }
    },

    async resetRuleOverrides() {
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/rule-overrides`, {
          method: "POST",
          body: JSON.stringify({ rule_overrides: [] }),
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    async addBusySlot(event) {
      event.preventDefault();
      const label = document.getElementById("busy-label").value.trim();
      const weekday = Number(document.getElementById("busy-weekday").value);
      const start_period = Number(document.getElementById("busy-start").value);
      const end_period = Number(document.getElementById("busy-end").value);
      const hard = document.getElementById("busy-hard").checked;
      if (!label) return;
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/busy-slots`, {
          method: "POST",
          body: JSON.stringify({ label, weekday, start_period, end_period, hard }),
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    async deleteBusySlot(slotId) {
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${ACTIVE_MEMBER_ID}/busy-slots/${slotId}`, {
          method: "DELETE",
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    openFriendModal() {
      const modal = document.getElementById("friend-modal");
      if (modal) {
        modal.classList.add("open");
        modal.setAttribute("aria-hidden", "false");
      }
    },

    closeFriendModal() {
      const modal = document.getElementById("friend-modal");
      if (modal) {
        modal.classList.remove("open");
        modal.setAttribute("aria-hidden", "true");
      }
    },

    async submitFriend() {
      const rawJson = document.getElementById("friend-json").value.trim();
      const nickname = document.getElementById("friend-nickname").value.trim();
      const tpl = document.getElementById("friend-template").value;
      let payload;
      if (rawJson) {
        try {
          payload = { profile_json: JSON.parse(rawJson) };
        } catch {
          showToast("粘贴的 JSON 格式无效，请检查后重试");
          return;
        }
      } else {
        if (!nickname) {
          showToast("请输入好友昵称，或粘贴好友的 JSON 档案");
          return;
        }
        payload = { nickname, rule_template_id: tpl || null };
      }
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
        window.location.reload();
      } catch (err) {
        showToast(err.message);
      }
    },

    async removeFriend(memberId, nickname) {
      if (!confirm(`确定从当前工作台移除「${nickname}」吗？`)) return;
      try {
        await apiFetch(`/api/plans/${PLAN_ID}/members/${memberId}`, { method: "DELETE" });
        const url = new URL(window.location.href);
        url.searchParams.delete("member");
        window.location.href = url.toString();
      } catch (err) {
        showToast(err.message);
      }
    },
  };

  // Tab switching
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b.dataset.tab === target;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", active ? "true" : "false");
      });
      document.querySelectorAll(".tab-pane").forEach((pane) => {
        pane.classList.toggle("active", pane.id === `tab-${target}`);
      });
    });
  });

  // Client-side filter chips
  document.querySelectorAll("#client-filter-chips .filter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const mode = chip.dataset.filter;
      document.querySelectorAll("#client-filter-chips .filter-chip").forEach((c) => {
        c.classList.toggle("active", c === chip);
      });
      document.querySelectorAll("#course-list .course-card").forEach((card) => {
        let visible = true;
        if (mode === "no-conflict") visible = card.dataset.hasSchedule === "1" && card.dataset.conflict !== "1";
        else if (mode === "gap-fill") visible = card.dataset.gap === "1";
        else if (mode === "joint-ok") visible = card.dataset.jointOk === "1";
        card.style.display = visible ? "" : "none";
      });
    });
  });

  // Hover ghost preview binding
  document.querySelectorAll("#course-list .course-card").forEach((card) => {
    card.addEventListener("mouseenter", () => {
      hoveredSectionId = card.dataset.sectionId;
      renderTimetable();
    });
    card.addEventListener("mouseleave", () => {
      hoveredSectionId = null;
      renderTimetable();
    });
  });

  // Week filter & Friend overlay toggle
  const weekSel = document.getElementById("week-filter");
  if (weekSel) {
    weekSel.addEventListener("change", () => {
      currentWeek = weekSel.value;
      renderTimetable();
    });
  }
  const overlayChk = document.getElementById("toggle-friend-overlay");
  if (overlayChk) {
    overlayChk.addEventListener("change", () => {
      showFriendOverlay = overlayChk.checked;
      renderTimetable();
    });
  }

  // Close modal on backdrop click
  const modal = document.getElementById("friend-modal");
  if (modal) {
    modal.addEventListener("click", (e) => {
      if (e.target === modal) window.plannerApp.closeFriendModal();
    });
  }

  renderTimetable();
})();
