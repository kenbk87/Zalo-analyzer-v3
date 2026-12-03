(() => {
  const BOOK_TITLE = 'Hướng dẫn xây dựng Zalo Analyzer 3.0';
  const source = document.getElementById('source');
  const contentRoot = document.getElementById('content-pages');
  const frontRoot = document.getElementById('front-pages');
  const tocSource = document.getElementById('toc-source');
  if (!source || !contentRoot) return;

  const mm = (v) => v;
  let chapterTitle = 'GIỚI THIỆU';
  let pageNo = 0;
  let current = null;

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function newPage(kind = 'content') {
    const page = el('section', 'page');
    if (kind === 'front') page.classList.add('front');
    const head = el('div', 'page-head');
    const brand = el('div', 'brand', 'Zalo Analyzer 3.0');
    const running = el('div', 'running', chapterTitle);
    head.append(brand, running);
    const body = el('div', 'page-body');
    const foot = el('div', 'page-foot');
    const left = el('div', 'foot-left', BOOK_TITLE);
    const folio = el('div', 'folio', '');
    foot.append(left, folio);
    page.append(head, body, foot);
    (kind === 'front' ? frontRoot : contentRoot).appendChild(page);
    return { page, body, running, folio };
  }

  function setHeader(state) {
    state.running.textContent = chapterTitle;
  }

  function ensurePage() {
    if (!current) {
      current = newPage();
      pageNo += 1;
      current.folio.textContent = String(pageNo);
      setHeader(current);
    }
    return current;
  }

  function nextPage() {
    current = null;
    return ensurePage();
  }

  function isHeading(node) {
    return node && /^H[23]$/.test(node.tagName);
  }

  function contentBottom(state) {
    const box = state.body.getBoundingClientRect();
    let bottom = box.top;
    for (const child of state.body.children) {
      bottom = Math.max(bottom, child.getBoundingClientRect().bottom);
    }
    return bottom;
  }

  function freeSpace(state) {
    const box = state.body.getBoundingClientRect();
    return box.bottom - contentBottom(state);
  }

  function isOverflowing(state) {
    return freeSpace(state) < -1;
  }

  // Khối "Cần tránh" thường là một danh sách ngắn. Nếu nó không vừa phần còn lại của trang,
  // chia danh sách theo từng mục thay vì đẩy cả khối sang trang mới (tránh trang gần trống).
  function makeListPart(block, label, list, subset, target) {
    const wrapper = block.cloneNode(false);
    wrapper.appendChild(label.cloneNode(true));
    const holder = list.cloneNode(false);
    for (const item of subset) holder.appendChild(item.cloneNode(true));
    wrapper.appendChild(holder);
    target.body.appendChild(wrapper);
    return wrapper;
  }

  function splitListPart(block, state) {
    const label = block.querySelector(':scope > .label');
    const list = block.querySelector(':scope > ul, :scope > ol');
    if (!label || !list || !list.children.length) return false;
    // Chỉ chia khối thuần danh sách; khối có đoạn văn/bảng/hình phải giữ nguyên để không mất nội dung.
    if (block.children.length !== 2 || block.children[0] !== label || block.children[1] !== list) return false;
    const items = Array.from(list.children);

    // Đo thử: chỉ chia khi mỗi bên còn ít nhất 2 mục, tránh trang chỉ có một gạch đầu dòng lạc lõng.
    const probe = makeListPart(block, label, list, [], state);
    const probeList = probe.querySelector(':scope > ul, :scope > ol');
    let fit = 0;
    for (const item of items) {
      probeList.appendChild(item.cloneNode(true));
      if (isOverflowing(state)) {
        probeList.lastElementChild.remove();
        break;
      }
      fit += 1;
    }
    probe.remove();
    if (fit < 2 || items.length - fit < 2) return false;

    makeListPart(block, label, list, items.slice(0, fit), state);
    const fresh = nextPage();
    const cont = makeListPart(block, label, list, items.slice(fit), fresh);
    cont.classList.add('continued');
    const contLabel = cont.querySelector(':scope > .label');
    if (contLabel) contLabel.insertAdjacentHTML('beforeend', '<span class="cont-mark"> · tiếp</span>');
    return true;
  }

  function addBlock(block) {
    const state = ensurePage();
    const clone = block.cloneNode(true);
    state.body.appendChild(clone);
    if (isOverflowing(state)) {
      // Danh sách trong khối ba phần được chia theo mục; các khối khác giữ nguyên.
      if (block.classList.contains('part') && block.querySelector(':scope > ul, :scope > ol')) {
        clone.remove();
        if (splitListPart(block, state)) return;
        state.body.appendChild(clone);
      }
      if (state.body.children.length === 1) {
        // Khối duy nhất vẫn quá cao: giữ nguyên, CSS đã giới hạn nội dung.
        return;
      }
      const move = [clone];
      const prev = clone.previousElementSibling;
      if (isHeading(prev)) move.unshift(prev);
      move.forEach((n) => n.remove());
      const fresh = nextPage();
      move.forEach((n) => fresh.body.appendChild(n));
    }
  }

  const blocks = Array.from(source.children);
  for (const block of blocks) {
    if (block.classList.contains('chapter-opener')) {
      if (current && current.body.children.length) current = null;
      chapterTitle = block.dataset.title || block.querySelector('h1')?.textContent || 'CHƯƠNG';
      current = newPage();
      pageNo += 1;
      current.folio.textContent = String(pageNo);
      setHeader(current);
      current.body.appendChild(block.cloneNode(true));
      current = null;
      continue;
    }
    if (block.classList.contains('page-break')) {
      current = null;
      continue;
    }
    // Heading cấp 2 bắt đầu một mục mới: tránh để tiêu đề nằm cuối trang.
    if (block.tagName === 'H2') {
      const state = ensurePage();
      if (state.body.children.length && freeSpace(state) < 28) current = null;
    }
    addBlock(block);
  }

  // ---- TOC: quét trang đã phân trang ----
  const entries = [];
  const pages = Array.from(contentRoot.querySelectorAll('.page'));
  pages.forEach((page, index) => {
    const op = page.querySelector('.chapter-opener');
    if (op) {
      entries.push({ level: 1, title: op.dataset.title || op.querySelector('h1')?.textContent || '', page: index + 1 });
    }
    page.querySelectorAll('h2').forEach((h) => {
      entries.push({ level: 2, title: h.textContent.replace(/\s+/g, ' ').trim(), page: index + 1 });
    });
  });

  // ---- trang bìa ----
  const cover = el('section', 'page cover');
  cover.innerHTML = `
    <div class='cover-inner'>
      <div class='badge'>Tài liệu thực hành · Bản 1.0</div>
      <div class='eyebrow'>Từ Python căn bản đến ứng dụng giám định</div>
      <h1>Xây dựng<br><span>Zalo Analyzer</span><br>3.0</h1>
      <div class='rule'></div>
      <p class='subtitle'>Hướng dẫn kiến trúc, luồng chức năng và phục hồi dữ liệu SQLite cho người mới học Python</p>
      <div class='art'><div class='ring'></div><div class='ring'></div><div class='ring'></div><div class='core'>DB<br>WAL<br>UI</div></div>
      <div class='meta'>
        <div><b>Zalo Analyzer 3.0.0</b>Mã nguồn: commit 0ddfc19<br>Python 3.11 · Tkinter · SQLite</div>
        <div style='text-align:right'><b>K3n</b>Thiết kế và phát triển<br>TP. Hồ Chí Minh · 30/11/2026</div>
      </div>
      <div class='footnote'>Tài liệu dành cho mục đích học tập và thực hành giám định kỹ thuật số.</div>
    </div>`;
  frontRoot.appendChild(cover);

  // ---- lời nói đầu ----
  const preface = el('section', 'page front');
  preface.innerHTML = `
    <div class='page-head'><div class='brand'>Zalo Analyzer 3.0</div><div class='running'>Lời nói đầu</div></div>
    <div class='page-body'>
      <div class='kicker' style='font-size:8pt;letter-spacing:.2em;text-transform:uppercase;color:#1f6f78;font-weight:800'>Lời nói đầu</div>
      <h1 style='font-size:24pt;line-height:1.15;color:#132a3a;margin:3mm 0 5mm;letter-spacing:-.03em'>Một phần mềm giám định<br>được xây dựng như thế nào?</h1>
      <p class='lead'>Tài liệu này kể lại quá trình xây dựng <b>Zalo Analyzer 3.0</b> từ góc nhìn của người viết mã: không chỉ “dùng thư viện nào”, mà là vì sao chọn kiến trúc đó, dữ liệu đi qua những đâu, và những quyết định nào giữ cho phần mềm không treo, không làm hỏng chứng cứ.</p>
      <p>Độc giả mục tiêu là người đã biết Python ở mức cơ bản: biến, hàm, lớp, danh sách, từ điển, <code class='inline'>pip</code> và môi trường ảo. Không cần kinh nghiệm giám định. Các khái niệm pháp y số sẽ được giải thích từ đầu, nhưng không thay thế khóa đào tạo chuyên môn.</p>
      <p>Mỗi mục trong tài liệu được chia thành ba phần cố định. <b>Lý thuyết cơ bản</b> giải thích khái niệm và lý do. <b>Thực tế trong phần mềm</b> chỉ ra đoạn mã, tên tệp và luồng chạy thật. <b>Cần tránh &amp; tối ưu</b> tổng hợp các bẫy thường gặp và cách cải thiện. Cách trình bày này giúp người mới đọc được cả “bản đồ” lẫn “đường đi”.</p>
      <div class='note ok'><b>Phạm vi:</b> tài liệu mô tả phiên bản 3.0.0 tại commit <code class='inline'>0ddfc19</code>. Một số đoạn mã được rút gọn để tập trung vào ý chính; mã đầy đủ nằm trong kho lưu trữ. Tài liệu không hướng dẫn vượt qua cơ chế bảo vệ thiết bị, không kèm dữ liệu vụ việc thật và không thay thế quy trình pháp lý.</div>
      <p class='small' style='margin-top:5mm'>Tài liệu được biên soạn ngày 30/11/2026. Mọi tên người, số điện thoại, nội dung tin nhắn trong ví dụ đều đã được loại bỏ hoặc thay bằng dữ liệu giả lập.</p>
    </div>
    <div class='page-foot'><div class='foot-left'>Hướng dẫn xây dựng Zalo Analyzer 3.0</div><div class='folio'>i</div></div>`;
  frontRoot.appendChild(preface);

  // ---- cách đọc ----
  const howto = el('section', 'page front');
  howto.innerHTML = `
    <div class='page-head'><div class='brand'>Zalo Analyzer 3.0</div><div class='running'>Cách đọc tài liệu</div></div>
    <div class='page-body'>
      <h1 style='font-size:23pt;color:#132a3a;margin:0 0 2mm;letter-spacing:-.03em'>Cách đọc tài liệu</h1>
      <p class='small' style='margin-bottom:5mm'>Ba khối màu xuất hiện ở mọi mục. Đọc theo thứ tự để hiểu lý thuyết, đối chiếu mã nguồn rồi rút ra bài học thiết kế.</p>
      <div class='legend'>
        <div class='item'><div class='swatch t'></div><div><b>Lý thuyết cơ bản</b><p>Khái niệm, nguyên lý và mô hình tư duy. Phần này độc lập với mã nguồn, có thể đọc trước.</p></div></div>
        <div class='item'><div class='swatch a'></div><div><b>Thực tế trong phần mềm</b><p>Tệp, hàm, đoạn mã và luồng chạy tương ứng. Đây là cầu nối giữa lý thuyết và sản phẩm.</p></div></div>
        <div class='item'><div class='swatch v'></div><div><b>Cần tránh &amp; tối ưu</b><p>Các bẫy, giới hạn và cách cải thiện. Ghi chú này hữu ích cả khi bảo trì lẫn khi viết báo cáo giám định.</p></div></div>
      </div>
      <h3 style='margin-top:6mm'>Quy ước trình bày</h3>
      <ul>
        <li><b>Đoạn mã</b> có nền tối, kèm đường dẫn tệp ở phía trên. Dấu <code class='inline'>…</code> biểu thị phần đã lược bỏ.</li>
        <li><b>Hộp ghi chú</b> viền xanh là kinh nghiệm thực hành; viền đỏ là cảnh báo có thể làm sai kết luận giám định.</li>
        <li><b>Thuật ngữ</b> được giữ nguyên tiếng Anh trong ngoặc khi cần tra cứu, ví dụ <i>write-ahead log</i> (WAL).</li>
        <li><b>Đường dẫn</b> dùng dấu <code class='inline'>/</code> cho dễ đọc; trên Windows, Python chấp nhận cả <code class='inline'>/</code>.</li>
      </ul>
      <div class='note'><b>Lộ trình gợi ý:</b> người mới nên đọc chương 1 → 2 → 3, làm lại ví dụ nhỏ; sau đó đọc chương 4 để hiểu giao diện, chương 5 để hiểu phục hồi, chương 6–7 để kiểm thử và vận hành. Người đã quen Python có thể đọc chương 3 và 5 trước.</div>
    </div>
    <div class='page-foot'><div class='foot-left'>Hướng dẫn xây dựng Zalo Analyzer 3.0</div><div class='folio'>ii</div></div>`;
  frontRoot.appendChild(howto);

  // ---- mục lục ----
  let tocPage = null;
  let tocBody = null;
  let tocIndex = 0;
  function newTocPage() {
    tocIndex += 1;
    const page = el('section', 'page front toc');
    page.innerHTML = `
      <div class='page-head'><div class='brand'>Zalo Analyzer 3.0</div><div class='running'>Mục lục</div></div>
      <div class='page-body'></div>
      <div class='page-foot'><div class='foot-left'>Hướng dẫn xây dựng Zalo Analyzer 3.0</div><div class='folio'>${roman(tocIndex + 2)}</div></div>`;
    frontRoot.appendChild(page);
    tocBody = page.querySelector('.page-body');
    if (tocIndex === 1) {
      const h = el('h1', '', 'Mục lục');
      h.style.cssText = 'font-size:23pt;color:#132a3a;margin:0 0 1mm;letter-spacing:-.03em';
      const sub = el('div', 'sub', 'Bảy chương · phụ lục tra cứu · bài tập và checklist');
      sub.style.cssText = 'color:#5d6d79;font-size:8.8pt;margin-bottom:5mm';
      tocBody.append(h, sub);
    }
    tocPage = page;
  }

  function roman(n) {
    const map = [[10,'x'],[9,'ix'],[5,'v'],[4,'iv'],[1,'i']];
    let out = '';
    for (const [v, s] of map) while (n >= v) { out += s; n -= v; }
    return out;
  }

  newTocPage();
  for (const entry of entries) {
    const row = el('div', 'toc-row ' + (entry.level === 1 ? 'lvl1' : 'lvl2'));
    const t = el('div', 't');
    t.textContent = entry.title;
    const dots = el('div', 'dots');
    const p = el('div', 'p', String(entry.page));
    row.append(t, dots, p);
    tocBody.appendChild(row);
    if (tocBody.scrollHeight > tocBody.clientHeight + 1) {
      row.remove();
      newTocPage();
      tocBody.appendChild(row);
    }
  }

  // Đưa front matter lên trước content trong DOM in.
  const book = document.getElementById('book');
  book.insertBefore(frontRoot, contentRoot);
  document.body.classList.add('ready');
})();