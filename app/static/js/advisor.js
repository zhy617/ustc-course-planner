(() => {
  const dialog = document.getElementById("advisor");
  const form = document.getElementById("advisor-form");
  const question = document.getElementById("advisor-question");
  const cloud = document.getElementById("advisor-cloud");
  const submit = form.querySelector("button[type=submit]");
  const status = document.getElementById("advisor-status");
  const results = document.getElementById("advisor-results");
  let active;

  document.getElementById("advisor-open").onclick = () => dialog.showModal();
  document.getElementById("advisor-close").onclick = () => dialog.close();
  dialog.addEventListener("close", () => {
    active?.abort();
    if (cloud) cloud.checked = false;
    status.textContent = "";
    results.replaceChildren();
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
      line(results, "p", answer.markdown_summary);
      for (const item of answer.recommendations) {
        const card = document.createElement("article");
        line(card, "h3", item.section_id + " · " + item.course_name);
        line(card, "p", item.why_recommended);
        if (online) line(card, "p", item.credit_fit_summary);
        line(card, "p", [...item.review_highlights, ...item.pitfall_warnings].join(" · "));
        results.append(card);
      }
    } catch (error) {
      if (!active.signal.aborted) status.textContent = "未完成分析。" + error.message;
    } finally {
      submit.disabled = false;
    }
  };
})();
