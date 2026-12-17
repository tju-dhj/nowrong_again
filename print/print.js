/* Page breaks use the installed fonts and actual measured geometry. */
window.paperReady = (async () => {
  const input = document.querySelector("#input");
  const container = document.querySelector("#pages");
  const template = document.querySelector("#sheet");
  const equations = [...input.querySelectorAll(".math")];
  function fallback(node, text) {
    node.textContent = text + node.dataset.suffix;
    node.classList.add("fallback");
    node.style.fontSize = "";
  }
  for (const node of equations) {
    const text = node.textContent;
    node.dataset.tex = text;
    try {
      if (text.length > 5000) throw new Error("formula too long");
      katex.render(text, node, {displayMode: node.classList.contains("display"), trust: false,
        output: "html", strict: "warn", throwOnError: true, maxSize: 10, maxExpand: 400});
      if (node.dataset.suffix) node.append(node.dataset.suffix);
    } catch (_) {
      fallback(node, text);
    }
  }
  // Force font resolution before measuring. Hidden content still participates in layout.
  input.getBoundingClientRect();
  await document.fonts.ready;
  for (const node of equations) {
    if (node.classList.contains("fallback")) continue;
    const max = node.closest(".copy").clientWidth - 2;
    const math = node.querySelector(".katex");
    const width = Math.max(node.scrollWidth, math.scrollWidth, math.getBoundingClientRect().width);
    if (width > max + 1) {
      const ratio = max / width;
      if (ratio < 0.65) fallback(node, node.dataset.tex);
      else node.style.fontSize = (ratio * 98) + "%";
    }
  }
  const mainList = [];
  function newPage() {
    if (mainList.length >= 500) throw new Error("打印页数超出上限。");
    const section = template.content.firstElementChild.cloneNode(true);
    container.append(section);
    const main = section.querySelector("main");
    mainList.push(main);
    return main;
  }
  function fits(main) {
    const last = main.lastElementChild;
    return !last || last.getBoundingClientRect().bottom <= main.getBoundingClientRect().bottom + 0.2;
  }
  // A single exceptionally long paragraph can cross pages. Never divide a rendered
  // equation, structured figure or Unicode code point. No untrusted HTML is re-parsed.
  function splitParagraph(main, chunk) {
    const copy = chunk.querySelector(".copy");
    if (!copy) throw new Error("无法拆分非文本段落。");
    const parts = [];
    let length = 0;
    for (const child of [...copy.childNodes]) {
      const chars = child.nodeType === Node.TEXT_NODE ? Array.from(child.textContent) : null;
      const count = chars ? chars.length : 1;
      parts.push({child, chars, offset: length, count});
      length += count;
    }
    function put(target, start, end) {
      const fragment = document.createDocumentFragment();
      for (const {child, chars, offset, count} of parts) {
        if (offset + count <= start || offset >= end) continue;
        if (chars) fragment.append(chars.slice(Math.max(0, start-offset), end-offset).join(""));
        else fragment.append(child.cloneNode(true));
      }
      target.replaceChildren(fragment);
    }
    let lo = 0, hi = length;
    while (hi - lo > 1) {
      const mid = Math.floor((lo+hi)/2);
      put(copy, 0, mid);
      if (fits(main)) lo = mid;
      else hi = mid;
    }
    if (!lo) throw new Error("请缩短题目中的超长公式。");
    put(copy, 0, lo);
    const rest = chunk.cloneNode(false);
    rest.classList.remove("with-figure");
    const restText = copy.cloneNode(false);
    rest.append(restText);
    put(restText, lo, length);
    return rest;
  }
  function splitBlock(main, block) {
    const rest = block.cloneNode(false);
    const title = block.firstElementChild.cloneNode(true);
    if (!title.classList.contains("continued")) {
      title.classList.add("continued");
      title.querySelector("strong").append("　（续）");
    }
    rest.append(title);
    while (block.children.length > 2 && !fits(main)) {
      rest.insertBefore(block.lastElementChild, title.nextSibling);
    }
    if (!fits(main)) {
      const chunk = block.lastElementChild;
      rest.insertBefore(splitParagraph(main, chunk), title.nextSibling);
    }
    return rest;
  }

  let page = newPage();
  for (const block of [...input.children]) {
    if (block.dataset.before && page.children.length) page = newPage();
    page.append(block);
    if (!fits(page) && page.children.length > 1) {
      page = newPage();
      page.append(block);
    }
    let current = block;
    while (!fits(page)) {
      current = splitBlock(page, current);
      page = newPage();
      page.append(current);
    }
  }
  input.remove();
  // Avoid isolating a single short diagnosis on the page before the study plan.
  if (document.body.classList.contains("report")) {
    for (let i=1; i < mainList.length; i++) {
      const last = mainList[i], prev = mainList[i-1];
      if (last.children.length !== 1 || !last.firstElementChild.matches(".diagnosis")) continue;
      while (last.children.length < 3 && prev.children.length > 3 && prev.lastElementChild.matches(".diagnosis")) {
        const candidate = prev.lastElementChild;
        if (candidate.querySelector(".continued")) break;
        last.prepend(candidate);
        if (!fits(last)) { prev.append(candidate); break; }
      }
    }
  }
  const num = n => String(n).padStart(2,"0");
  for (let i = 0; i < mainList.length; i++) {
    const main = mainList[i];
    main.closest(".sheet").querySelector("footer .folio").textContent = num(i+1) + "  /  " + num(mainList.length);
    main.querySelectorAll(".exercise").forEach(el => el.classList.add("stretch"));
  }
  await document.fonts.ready;
  return {ok: mainList.every(main => fits(main) && main.scrollWidth <= main.clientWidth + 2), pages: mainList.length};
})();
