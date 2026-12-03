'use strict';

(() => {
  const SVGOV = (window.SVGOV = window.SVGOV || {});
  const $ = (id) => document.getElementById(id);

  const state = {
    ready: false,
    folder: '',
    pairs: [],
    selected: null,
    busy: false,
    preview: null,
  };

  const splashStartedAt = performance.now();
  let apiReady = false;
  const bridge = () => window.pywebview.api;

  /* —— 启动 ————————————————————————————————————— */

  function boot() {
    if (apiReady) return;
    if (!window.pywebview || !window.pywebview.api) {
      window.addEventListener('pywebviewready', boot);
      return;
    }
    apiReady = true;
    init();
  }

  async function init() {
    bindUI();
    try {
      const info = await bridge().init();
      state.ready = true;
      SVGOV.ready = true;
      if (info && info.version) $('caption-version').textContent = 'v' + info.version;
      if (info && info.settings) {
        $('watch-enabled').checked = info.settings.watch_enabled;
        $('max-depth').value = info.settings.max_depth;
        $('output-subdir').checked = info.settings.output_subdir;
        $('startup-enabled').checked = info.settings.startup_enabled;
        $('output-format').value = info.settings.output_format;
        $('jpeg-quality').value = info.settings.jpeg_quality;
        $('text-scale').value = info.settings.text_scale;
        $('jpeg-quality').disabled = info.settings.output_format !== 'jpg';
        $('status-right').textContent = info.settings.output_format.toUpperCase() +
          (info.settings.output_format === 'jpg' ? ' · 品质 ' + info.settings.jpeg_quality + '%' : ' · 无损');
        $('watch-folder').textContent = '监听目录：' + (info.settings.watch_folder || '未设置');
      }
      log('就绪：把文件夹拖入窗口，或点击「打开文件夹…」');
      setStatus('就绪');
      if (info && info.folder) await loadFolder(info.folder);
    } catch (err) {
      setStatus('初始化失败：' + err);
    } finally {
      const remaining = Math.max(0, 3000 - (performance.now() - splashStartedAt));
      window.setTimeout(() => {
        $('splash').hidden = true;
      }, remaining);
    }
  }

  /* —— 文件夹载入 ——————————————————————————————— */

  async function loadFolder(path) {
    setStatus('正在扫描 ' + path);
    const result = await bridge().scan_folder(path);
    applyScan(result);
  }

  function applyScan(result) {
    if (!result || result.error) {
      const message = (result && result.error) || '扫描失败';
      setStatus(message);
      log(message);
      return;
    }
    state.folder = result.folder;
    state.pairs = result.pairs || [];
    $('folder-path').textContent = result.folder;
    $('watch-folder').textContent = '监听目录：' + result.folder;
    renderRows();
    updateStats(result.stats || {});
    $('btn-generate').disabled = state.busy || state.pairs.length === 0;

    if (state.pairs.length) {
      selectPair(state.pairs[0].key);
      setStatus('已载入 ' + state.pairs.length + ' 对有效数据');
      log('扫描 ' + result.folder + '：有效 ' + state.pairs.length + ' 对');
    } else {
      clearPreview();
      setStatus('没有有效数据：图片必须存在同名 SVG');
      log('扫描 ' + result.folder + '：没有找到「图片 + 同名 SVG」的数据对');
    }
  }

  function renderRows() {
    const rows = $('rows');
    rows.textContent = '';
    for (const pair of state.pairs) {
      const tr = document.createElement('tr');
      tr.dataset.key = pair.key;

      const nameCell = document.createElement('td');
      nameCell.textContent = pair.key.includes('\\') || pair.key.includes('/')
        ? pair.key + pair.imageName.slice(pair.imageName.lastIndexOf('.'))
        : pair.imageName;
      nameCell.title = pair.imageName + '  ↔  ' + pair.svgName;

      const formatCell = document.createElement('td');
      formatCell.textContent = pair.format || '';

      const sizeCell = document.createElement('td');
      sizeCell.textContent = pair.size || '';

      const outCell = document.createElement('td');
      outCell.className = 'out-cell';
      if (pair.outputExists) {
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.textContent = '已有';
        outCell.appendChild(badge);
      } else {
        outCell.textContent = '—';
      }

      tr.append(nameCell, formatCell, sizeCell, outCell);
      rows.appendChild(tr);
    }
    $('grid').hidden = state.pairs.length === 0;
    $('list-empty').hidden = state.pairs.length > 0;
  }

  function updateStats(stats) {
    const pairs = stats.pairs || 0;
    $('status-mid').textContent = pairs + ' 对';
    $('list-hint').textContent =
      '有效 ' + pairs + ' 对 / 图片 ' + (stats.images || 0) + ' 张 / 缺 SVG ' +
      (stats.missing_svg || 0) + ' 张';
  }

  /* —— 预览 ————————————————————————————————————— */

  async function selectPair(key) {
    state.selected = key;
    for (const tr of $('rows').children) {
      tr.classList.toggle('selected', tr.dataset.key === key);
    }
    const row = findRow(key);
    if (row) row.scrollIntoView({ block: 'nearest' });

    const payload = await bridge().preview(key);
    if (!payload || payload.error) {
      const message = (payload && payload.error) || '预览失败';
      setStatus(message);
      log(message);
      return;
    }
    showPreview(payload);
  }

  async function showPreview(payload) {
    state.preview = payload;
    try {
      const svgUrl = await prepareSvg(payload.svgUrl, payload.textScale || 1);
      if (state.preview !== payload) return;
      $('img-base').src = payload.imageUrl;
      $('img-svg').src = svgUrl;
      $('img-svg').hidden = !$('show-overlay').checked;
      $('frame').hidden = false;
      $('preview-empty').hidden = true;
      $('info-size').textContent = payload.width + ' × ' + payload.height + ' px';
      $('info-out').textContent =
        payload.outWidth + ' × ' + payload.outHeight + ' px（' + payload.scale + '×）';
      $('info-name').textContent =
        payload.outputName + (payload.outputExists ? '（已存在，将覆盖）' : '');
      requestAnimationFrame(fitFrame);
    } catch (err) {
      const message = 'SVG 文字排版失败：' + ((err && err.message) || err);
      setStatus(message);
      log(message);
    }
  }

  function clearPreview() {
    state.preview = null;
    state.selected = null;
    $('frame').hidden = true;
    $('preview-empty').hidden = false;
    $('img-base').removeAttribute('src');
    $('img-svg').removeAttribute('src');
    $('info-size').textContent = '—';
    $('info-out').textContent = '—';
    $('info-name').textContent = '—';
  }

  function fitFrame() {
    const preview = state.preview;
    if (!preview) return;
    const stage = $('preview-stage');
    const availableWidth = stage.clientWidth - 16;
    const availableHeight = stage.clientHeight - 16;
    if (availableWidth <= 0 || availableHeight <= 0) return;
    const ratio = Math.min(availableWidth / preview.width, availableHeight / preview.height);
    const frame = $('frame');
    frame.style.width = Math.max(1, Math.floor(preview.width * ratio)) + 'px';
    frame.style.height = Math.max(1, Math.floor(preview.height * ratio)) + 'px';
  }

  function findRow(key) {
    return Array.prototype.find.call(
      $('rows').children,
      (tr) => tr.dataset.key === key
    ) || null;
  }

  /* —— 生成 ————————————————————————————————————— */

  async function generate() {
    if (state.busy) return;
    const result = await bridge().generate($('output-subdir').checked);
    if (!result || result.error) {
      const message = (result && result.error) || '无法开始生成';
      setStatus(message);
      log(message);
      return;
    }
    state.busy = true;
    setBusy(true);
    $('progress-fill').style.width = '0%';
    $('progress-text').textContent = '0 / ' + result.total;
    log('开始生成 ' + result.total + ' 个文件（3 倍分辨率 · ' +
      $('output-format').value.toUpperCase() + ' · 输出到「' +
      (result.subdir ? '叠加图/' : './') + '」）');
  }

  async function cancel() {
    await bridge().cancel();
  }

  function setBusy(busy) {
    $('btn-choose').disabled = busy;
    $('btn-generate').disabled = busy || state.pairs.length === 0;
    $('btn-cancel').disabled = !busy;
  }

  /* —— Python → JS 推送 ————————————————————————— */

  SVGOV.onScanResult = (result) => {
    applyScan(result);
  };

  SVGOV.onProgress = (data) => {
    const total = data.total || 0;
    const done = data.state === '生成中' ? data.index - 1 : data.index;
    const percent = total ? Math.min(100, Math.round((done * 100) / total)) : 0;
    $('progress-fill').style.width = percent + '%';
    $('progress-text').textContent = data.index + ' / ' + total;
    setStatus(data.state + '：' + data.stem);

    const row = findRow(data.key || data.stem);
    if (row) {
      const cell = row.querySelector('.out-cell');
      if (cell) {
        if (data.state === '已生成') {
          cell.textContent = '';
          const badge = document.createElement('span');
          badge.className = 'badge';
          badge.textContent = '完成';
          cell.appendChild(badge);
        } else if (data.state === '失败') {
          cell.textContent = '失败';
        } else {
          cell.textContent = '生成中…';
        }
      }
      row.scrollIntoView({ block: 'nearest' });
    }
  };

  SVGOV.onAutoStarted = (data) => {
    log('监听到 ' + data.total + ' 对新增或变更数据，开始自动合成');
  };

  SVGOV.onWatchStatus = (data) => {
    $('watch-state').textContent = data.watch;
    $('compose-state').textContent = data.compose;
    $('disk-free').textContent = data.free_mb === null ? '—' : data.free_mb + ' MB';
  };

  SVGOV.onDone = (data) => {
    state.busy = false;
    setBusy(false);
    if (data.automatic) {
      const autoSummary = '自动合成完成：成功 ' + data.written + '，失败 ' + data.failed;
      setStatus(autoSummary);
      log(autoSummary);
      return;
    }
    const summary = data.cancelled
      ? '已取消：完成 ' + data.written + ' / ' + data.total + '，失败 ' + data.failed
      : '完成：成功 ' + data.written + '，失败 ' + data.failed + '（' + data.elapsed + ' 秒）';
    setStatus(summary);
    log(summary);
    $('progress-text').textContent =
      (data.cancelled ? data.written : data.total) + ' / ' + data.total;
    if (!data.cancelled) $('progress-fill').style.width = '100%';
    if (state.selected) {
      bridge().preview(state.selected).then((payload) => {
        if (payload && !payload.error) showPreview(payload);
      });
    }
  };

  SVGOV.onLog = (data) => {
    if (data && data.reset) $('log').textContent = '';
    if (data && data.text) log(data.text);
  };

  /* —— 浏览器内合成（Python 调用） ————————————————— */

  function overlaps(a, b, gap) {
    return a.left < b.right + gap && a.right + gap > b.left &&
      a.top < b.bottom + gap && a.bottom + gap > b.top;
  }

  function layoutSvgText(svg, textScale) {
    const host = document.createElement('div');
    host.style.cssText = 'position:fixed;left:-100000px;top:0;visibility:hidden;pointer-events:none';
    host.appendChild(svg);
    document.body.appendChild(host);
    try {
      const fontNodes = Array.from(svg.querySelectorAll('text, tspan'));
      const fontSizes = new Map(fontNodes.map((node) => [
        node, parseFloat(getComputedStyle(node).fontSize),
      ]));
      const texts = Array.from(svg.querySelectorAll('text')).map((node) => ({
        node,
        fontNodes: [node, ...Array.from(node.querySelectorAll('tspan'))],
      }));
      const setScale = (item, scale) => {
        for (const node of item.fontNodes) {
          const size = fontSizes.get(node);
          if (Number.isFinite(size) && size > 0) {
            node.style.setProperty('font-size', (size * scale) + 'px', 'important');
          }
        }
      };
      const bounds = svg.getBoundingClientRect();
      for (const item of texts) {
        setScale(item, textScale);
        let rect = item.node.getBoundingClientRect();
        if (rect.width <= bounds.width && rect.height <= bounds.height) continue;
        let low = 0.01;
        let high = textScale;
        for (let iteration = 0; iteration < 20; iteration += 1) {
          const scale = (low + high) / 2;
          setScale(item, scale);
          rect = item.node.getBoundingClientRect();
          if (rect.width <= bounds.width && rect.height <= bounds.height) low = scale;
          else high = scale;
        }
        setScale(item, low);
      }

      const gap = 2;
      const placed = [];
      const positioned = texts
        .map((item) => ({ ...item, rect: item.node.getBoundingClientRect() }))
        .filter((item) => item.rect.width > 0 && item.rect.height > 0)
        .sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left);
      const matrix = svg.getScreenCTM();
      if (!matrix) return;
      const inverse = matrix.inverse();
      const localOrigin = new DOMPoint(0, 0).matrixTransform(inverse);
      const setOffset = (item, original, x, y) => {
        const local = new DOMPoint(x, y).matrixTransform(inverse);
        item.node.setAttribute('transform', original + ' translate(' +
          (local.x - localOrigin.x) + ' ' + (local.y - localOrigin.y) + ')');
      };
      const inside = (rect) => rect.left >= bounds.left - 0.1 &&
        rect.right <= bounds.right + 0.1 && rect.top >= bounds.top - 0.1 &&
        rect.bottom <= bounds.bottom + 0.1;

      for (const item of positioned) {
        const original = item.node.getAttribute('transform') || '';
        const initial = item.node.getBoundingClientRect();
        const x = Math.max(bounds.left - initial.left, Math.min(0, bounds.right - initial.right));
        const candidates = [0, bounds.top - initial.top, bounds.bottom - initial.bottom];
        for (const other of placed) {
          candidates.push(other.bottom - initial.top + gap);
          candidates.push(other.top - initial.bottom - gap);
        }
        candidates.sort((a, b) => Math.abs(a) - Math.abs(b) || b - a);

        let best = { x, y: 0, inside: false, collisions: Infinity };
        for (const y of candidates) {
          setOffset(item, original, x, y);
          const rect = item.node.getBoundingClientRect();
          const withinBounds = inside(rect);
          const collisions = placed.reduce(
            (count, other) => count + (overlaps(rect, other, gap) ? 1 : 0), 0
          );
          if ((withinBounds && !best.inside) ||
              (withinBounds === best.inside && collisions < best.collisions)) {
            best = { x, y, inside: withinBounds, collisions };
            if (withinBounds && collisions === 0) break;
          }
        }
        setOffset(item, original, best.x, best.y);
        placed.push(item.node.getBoundingClientRect());
      }
    } finally {
      host.remove();
    }
  }

  async function prepareSvg(svgUrl, textScale) {
    if (textScale === 1) return svgUrl;
    const response = await fetch(svgUrl);
    const source = await response.text();
    const documentSvg = new DOMParser().parseFromString(source, 'image/svg+xml');
    if (documentSvg.querySelector('parsererror')) throw new Error('SVG 解析失败');
    const svg = documentSvg.documentElement;
    layoutSvgText(svg, textScale);
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(svg));
  }

  function loadImage(url) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = () => reject(new Error('图片解码失败'));
      image.src = url;
    });
  }

  SVGOV.renderAndEncode = (payload, token) => {
    (async () => {
      let canvas = null;
      try {
        const svgUrl = await prepareSvg(payload.svgUrl, payload.textScale || 1);
        const [base, overlay] = await Promise.all([
          loadImage(payload.imageUrl),
          loadImage(svgUrl),
        ]);

        canvas = document.createElement('canvas');
        canvas.width = payload.outWidth;
        canvas.height = payload.outHeight;

        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(base, 0, 0, canvas.width, canvas.height);
        ctx.drawImage(overlay, 0, 0, canvas.width, canvas.height);

        const mime = payload.format === 'jpg' ? 'image/jpeg' : 'image/png';
        const dataUrl = canvas.toDataURL(mime, payload.quality || 0.95);
        await bridge().render_result(token, dataUrl, null);
      } catch (err) {
        const message = (err && err.message) ? err.message : String(err);
        try {
          await bridge().render_result(token, null, message);
        } catch (ignored) {
          /* 窗口已关闭 */
        }
      } finally {
        if (canvas) {
          canvas.width = 0;
          canvas.height = 0;
        }
      }
    })();
  };

  /* —— 界面绑定 ————————————————————————————————— */

  function bindUI() {
    $('btn-choose').addEventListener('click', chooseFolder);
    $('btn-drop').addEventListener('click', showDropHint);
    $('btn-generate').addEventListener('click', generate);
    $('btn-cancel').addEventListener('click', cancel);
    $('btn-open').addEventListener('click', openOutput);
    $('btn-watch-folder').addEventListener('click', chooseFolder);
    $('startup-enabled').addEventListener('change', saveStartupSetting);
    $('watch-enabled').addEventListener('change', saveWatchSettings);
    $('max-depth').addEventListener('change', saveWatchSettings);
    $('output-format').addEventListener('change', saveFormatSettings);
    $('jpeg-quality').addEventListener('change', saveFormatSettings);
    $('text-scale').addEventListener('change', saveTextScale);
    $('output-subdir').addEventListener('change', async (event) => {
      const result = await bridge().update_output_setting(event.target.checked);
      if (result && result.error) log(result.error);
    });

    $('rows').addEventListener('click', (event) => {
      const row = event.target.closest('tr');
      if (!row || state.busy) return;
      selectPair(row.dataset.key);
    });

    $('show-overlay').addEventListener('change', (event) => {
      $('img-svg').hidden = !event.target.checked;
    });

    document.querySelectorAll('.menu-title').forEach((button) => {
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        toggleMenu(button.dataset.menu);
      });
    });
    document.querySelectorAll('.menu-popup button').forEach((button) => {
      button.addEventListener('click', () => {
        closeMenus();
        runCommand(button.dataset.cmd);
      });
    });
    document.addEventListener('click', closeMenus);

    $('dialog-close').addEventListener('click', closeDialog);
    $('modal').addEventListener('click', (event) => {
      if (event.target === $('modal')) closeDialog();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      closeMenus();
      closeDialog();
    });

    if (window.ResizeObserver) {
      new ResizeObserver(fitFrame).observe($('preview-stage'));
    } else {
      window.addEventListener('resize', fitFrame);
    }
    window.addEventListener('resize', fitFrame);
  }

  async function saveFormatSettings() {
    const format = $('output-format').value;
    const result = await bridge().update_format_settings(format, Number($('jpeg-quality').value));
    if (result.error) {
      log(result.error);
      setStatus(result.error);
      return;
    }
    $('jpeg-quality').value = result.jpeg_quality;
    $('jpeg-quality').disabled = format !== 'jpg';
    $('status-right').textContent = format.toUpperCase() +
      (format === 'jpg' ? ' · 品质 ' + result.jpeg_quality + '%' : ' · 无损');
    log('输出设置：' + format.toUpperCase() +
      (format === 'jpg' ? '，品质 ' + result.jpeg_quality : ''));
  }

  async function saveTextScale() {
    const result = await bridge().update_text_scale(Number($('text-scale').value));
    if (result.error) {
      log(result.error);
      setStatus(result.error);
      return;
    }
    $('text-scale').value = result.text_scale;
    log('SVG 文字倍率：' + result.text_scale + '×（自动避免文字重叠和溢出）');
    if (state.selected) selectPair(state.selected);
  }

  async function saveStartupSetting(event) {
    const checkbox = event.target;
    checkbox.disabled = true;
    try {
      const result = await bridge().update_startup_setting(checkbox.checked);
      if (result.error) {
        checkbox.checked = result.enabled;
        log(result.error);
        setStatus(result.error);
        return;
      }
      checkbox.checked = result.enabled;
      const message = result.enabled
        ? '已创建开机启动快捷方式，下次登录将最小化启动'
        : '已取消开机静默自启动';
      log(message);
      setStatus(message);
    } finally {
      checkbox.disabled = false;
    }
  }

  async function saveWatchSettings() {
    const result = await bridge().update_watch_settings(
      $('watch-enabled').checked,
      Number($('max-depth').value)
    );
    if (result && result.error) {
      log(result.error);
      setStatus(result.error);
      return;
    }
    $('max-depth').value = result.max_depth;
    log((result.watch_enabled ? '已启用' : '已关闭') +
      '递归监听，最大层级 ' + result.max_depth);
  }

  async function chooseFolder() {
    if (state.busy) return;
    setStatus('请选择图片所在文件夹…');
    const result = await bridge().choose_folder();
    if (!result || result.cancelled) {
      setStatus(state.folder ? '已取消' : '就绪');
      return;
    }
    applyScan(result);
  }

  function showDropHint() {
    setStatus('请在弹出的「拖入文件夹」窗口中拖入文件夹');
    bridge().open_drop_window();
  }

  async function openOutput() {
    const result = await bridge().open_output_folder();
    if (result && result.error) {
      setStatus(result.error);
      log(result.error);
    }
  }

  function toggleMenu(name) {
    const popup = document.querySelector('.menu-popup[data-popup="' + name + '"]');
    const isOpen = popup && !popup.hidden;
    closeMenus();
    if (popup && !isOpen) {
      popup.hidden = false;
      document
        .querySelector('.menu-title[data-menu="' + name + '"]')
        .classList.add('open');
    }
  }

  function closeMenus() {
    document.querySelectorAll('.menu-popup').forEach((popup) => {
      popup.hidden = true;
    });
    document.querySelectorAll('.menu-title').forEach((button) => {
      button.classList.remove('open');
    });
  }

  function runCommand(command) {
    switch (command) {
      case 'choose':
        chooseFolder();
        break;
      case 'refresh':
        if (state.folder) loadFolder(state.folder);
        else setStatus('尚未选择文件夹');
        break;
      case 'open':
        openOutput();
        break;
      case 'quit':
        bridge().quit();
        break;
      case 'guide':
        showDialog(
          '使用说明',
          '1. 把图片文件夹拖入窗口，或点击「打开文件夹…」。\n' +
          '2. 同名 SVG 与图片配对：如 _NG_01246.bmp ↔ _NG_01246.svg。\n' +
          '3. 点击列表行可查看「原图 + SVG」叠加预览。\n' +
          '4. 选择 JPG、BMP 或 PNG；JPG 品质可设为 1–100。SVG 文字倍率可设为 0.1–4，小于 1 时缩小。\n' +
          '   自动调整文字大小和位置以避免重叠、溢出。设置自动保存。\n' +
          '   点击「开始生成」，按原图 3 倍分辨率保存为 {文件名}_叠加图.格式。\n' +
          '5. 勾选「输出到叠加图目录」时输出到所选文件夹下的「叠加图」子文件夹；\n' +
          '   未勾选时输出到原图同目录。已存在时直接覆盖。\n' +
          '6. 勾选「启用监听」后递归扫描目录，最大层级 0 表示仅当前目录。\n' +
          '   新增或变更的数据对稳定后自动合成到各原图所在目录；设置会自动保存。\n' +
          '7. 监听栏显示监听状态、合成状态及监听目录所在磁盘的剩余空间。\n' +
          '8. 「设置监听目录…」会持久化目录，下次启动自动恢复。\n' +
          '9. 勾选「设置开机静默自启动」会在 shell:startup 创建快捷方式，登录后最小化启动。'
        );
        break;
      case 'about':
        showDialog(
          '关于 SvgOverlayPy',
          'SvgOverlayPy 叠加图生成器\n版本 ' + $('caption-version').textContent +
          '\n\npywebview / WebView2 渲染 · Pillow 解码\n界面风格：Windows 95'
        );
        break;
      default:
        break;
    }
  }

  /* —— 弹窗 / 日志 / 状态栏 ——————————————————————— */

  function showDialog(title, body) {
    $('dialog-title').textContent = title;
    $('dialog-body').textContent = body;
    $('modal').hidden = false;
    $('dialog-close').focus();
  }

  function closeDialog() {
    $('modal').hidden = true;
  }

  function log(text) {
    const box = $('log');
    const line = document.createElement('span');
    line.className = 'line';
    line.dataset.time = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    line.textContent = text;
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
    while (box.children.length > 300) box.removeChild(box.firstChild);
  }

  function setStatus(text) {
    $('status-left').textContent = text;
  }

  boot();
})();
