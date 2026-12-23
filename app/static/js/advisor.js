(() => {
  const dialog = document.getElementById("advisor");
  const form = document.getElementById("advisor-form");
  const question = document.getElementById("advisor-question");
  const cloud = document.getElementById("advisor-cloud");
  const submit = form.querySelector("button[type=submit]");
  const status = document.getElementById("advisor-status");
  const results = document.getElementById("advisor-results");
  const edit = document.getElementById("advisor-edit");
  let active;

  function resetResults() {
    status.textContent = "";
    results.replaceChildren();
    dialog.scrollTop = 0;
    edit.hidden = true;
    form.hidden = false;
  }

  edit.onclick = () => {
    resetResults();
    question.focus();
  };

  document.getElementById("advisor-open").onclick = () => dialog.showModal();
  document.getElementById("advisor-close").onclick = () => dialog.close();
  dialog.addEventListener("close", () => {
    active?.abort();
    if (cloud) cloud.checked = false;
    resetResults();
  });
  form.querySelectorAll("[data-prompt]").forEach((button) => {
    button.onclick = () => {
      question.value = button.dataset.prompt;
      question.focus();
    };
  });

  function line(parent, tag, text) {
    if (!text) return;
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
  }

  const tiers = [
    ["available", "已确认可共同选修"],
    ["pending", "待核实"],
    ["blocked", "已排除"],
  ];

  function renderSection(row, recommendation, tier) {
    const card = document.createElement("article");
    const heading = document.createElement("div");
    heading.className = "advisor-card-heading";
    line(heading, "h4", row.section_id + " · " + row.course_name);
    if (recommendation) line(heading, "strong", "优先 " + recommendation.rank);
    if (row.missing_schedule) line(heading, "strong", "时段缺失");
    card.append(heading);

    const meta = [row.credits + " 学分"];
    if (row.rating != null) meta.push("评课 " + row.rating + "/10");
    if (!row.missing_schedule) meta.push(row.meetings_display);
    line(card, "small", meta.join("　"));
    line(card, "p", row.reason);
    if (tier !== "blocked") line(card, "p", row.credit_fit_summary);
    if (recommendation) {
      line(card, "small", [...recommendation.review_highlights, ...recommendation.pitfall_warnings].join(" · "));
    }
    return card;
  }

  function renderGroups(answer) {
    const ranked = new Map(answer.recommendations.map((r) => [r.section_id, r]));
    const shortcuts = document.createElement("div");
    shortcuts.className = "advisor-shortcuts";
    results.append(shortcuts);
    line(results, "p", answer.markdown_summary);
    for (const [tier, label] of tiers) {
      const rows = answer.groups[tier];
      const group = document.createElement("section");
      group.className = "advisor-group";
      group.dataset.tier = tier;
      group.tabIndex = -1;
      const shortcut = document.createElement("button");
      shortcut.type = "button";
      shortcut.dataset.tier = tier;
      shortcut.textContent = (tier === "available" ? "已确认" : label) + " " + rows.length;
      shortcut.onclick = () => {
        group.focus({ preventScroll: true });
        group.scrollIntoView({ block: "start" });
      };
      shortcuts.append(shortcut);
      line(group, "h3", label + " · " + rows.length + " 个班次");
      const more = document.createElement("details");
      const limit = tier === "available" ? 3 : 2;
      if (rows.length > limit) line(more, "summary", "其余 " + (rows.length - limit) + " 个班次");
      rows.forEach((row, i) => {
        const target = i < limit ? group : more;
        target.append(renderSection(row, ranked.get(row.section_id), tier));
      });
      if (rows.length > limit) group.append(more);
      results.append(group);
    }
  }

  form.onsubmit = async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const sectionIds = Array.from(document.querySelectorAll("#course-list .course-card"))
      .filter((card) => card.style.display !== "none").map((card) => card.dataset.sectionId);
    results.replaceChildren();
    if (!sectionIds.length) {
      status.textContent = "当前列表为空，请先调整筛选条件。";
      return;
    }
    const filters = new URLSearchParams(location.search);
    const body = { question: question.value.trim() || question.placeholder,
      section_ids: sectionIds, local_only: !cloud?.checked };
    for (const key of ["course", "q", "dept", "level", "limit"]) {
      if (filters.get(key)) body[key] = filters.get(key);
    }
    submit.disabled = true;
    status.textContent = "正在核对 " + sectionIds.length + " 个班次…";
    active = new AbortController();
    try {
      const response = await fetch(form.dataset.url, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body), signal: active.signal,
      });
      const data = await response.json();
      const answer = data.response;
      if (!response.ok || !answer?.ok) throw new Error(data.error || "分析失败，请稍后重试。");
      const online = answer.mode === "deepseek";
      status.textContent = (online ? "DeepSeek 建议 · 请核实教务信息" : "本地分析") +
        (answer.error ? " · " + answer.error : "");
      renderGroups(answer);
      form.hidden = true;
      edit.hidden = false;
      status.focus({ preventScroll: true });
      dialog.scrollTop = 0;
    } catch (error) {
      if (!active.signal.aborted) status.textContent = "未完成分析。" + error.message;
    } finally {
      submit.disabled = false;
    }
  };
})();
