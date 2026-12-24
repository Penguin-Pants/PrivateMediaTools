'use strict';

(() => {
  const byId = (id) => document.getElementById(id);
  if (location.protocol === 'file:') {
    byId('startup').hidden = false;
    return;
  }

  const presets = {
    Natural: { red: -0.12, green: 0.03, blue: 0.04, saturation: 0.90 },
    Balanced: { red: -0.20, green: 0.06, blue: 0.08, saturation: 0.85 },
    Aggressive: { red: -0.30, green: 0.10, blue: 0.12, saturation: 0.76 },
  };
  const keys = Object.keys(presets.Natural);
  const unchanged = { red: 0, green: 0, blue: 0, saturation: 1 };
  const videos = [];
  const results = new Set();
  const source = byId('video-source');
  const picture = byId('video-picture');
  const drawPicture = globalThis.RlcLive.start(picture);
  const splits = { original: 1, split: 0.5, corrected: 0 };
  const presetButtons = [...document.querySelectorAll('[data-preset]')];
  const viewButtons = [...document.querySelectorAll('[data-view]')];
  const list = byId('videos');
  let current;
  let preview;
  let active;
  let loading = false;
  let running;
  let turn = 0;
  let clip;
  const jobId = new URLSearchParams(location.search).get('job');
  let shared = { preset: 'auto-Natural', automatic: 'Natural' };
  let sharedCustom = null;
  let view = 'corrected';
  byId('video-app').hidden = false;

  function say(message) {
    byId('video-status').textContent = message;
  }

  function values(video) {
    const chosen = video?.override || shared;
    // The launcher measures a video once. After that, the page knows the values of all automatic modes.
    const found = chosen.automatic && video?.automatic?.settings[chosen.automatic];
    return found ? { preset: chosen.preset, ...found } : chosen;
  }

  function describeValues(settings) {
    return keys.map((key) => key + ' ' + settings[key].toFixed(2)).join(', ');
  }

  function describeAutomatic({ settings, confidence, reasons }, mode) {
    const same = keys.every((key) => settings[mode][key] === unchanged[key]);
    return (same ? 'No correction. ' : '') + 'Confidence: ' + confidence + '. ' + reasons.join(' ');
  }

  function renderControls() {
    const busy = Boolean(active);
    const checked = videos.some((video) => video.checked);
    for (const id of ['video-settings', 'video-start']) byId(id).disabled = busy;
    // A live preview that loads does not block the list.
    const locked = busy && !loading;
    for (const id of ['video-files', 'video-destination']) byId(id).disabled = locked;
    for (const id of ['video-all', 'video-none']) byId(id).disabled = locked || !videos.length;
    byId('video-clear').disabled = busy || !videos.length;
    byId('video-preview').disabled = busy || !current || Boolean(preview);
    byId('video-export').disabled = busy || !checked;
    byId('video-cancel').disabled = !busy;
    for (const id of ['video-export-one', 'video-make-clip']) byId(id).disabled = busy;
    for (const id of ['video-player', 'video-apply']) byId(id).hidden = !preview;
    byId('video-scope').options[1].disabled = !current;
    byId('video-reset').disabled = !current?.override;
  }

  function renderList() {
    list.replaceChildren();
    for (const item of videos) {
      const row = document.createElement('li');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = item.checked;
      box.disabled = Boolean(active) && !loading;
      box.setAttribute('aria-label', 'Check ' + item.file.name);
      box.onchange = () => {
        item.checked = box.checked;
        renderControls();
      };
      const open = document.createElement('button');
      open.type = 'button';
      open.disabled = Boolean(active) && !loading;
      open.textContent = item.file.name + (item.override ? ' · Override' : '');
      open.setAttribute('aria-current', String(item === current));
      open.onclick = () => {
        if (item !== current) {
          discardPreview();
          current = item;
          byId('video-start').value = '0';
        }
        render();
        if (!preview) void openPreview();
      };
      row.append(box, open);
      list.append(row);
    }
  }

  function showSettings() {
    const chosen = (byId('video-scope').value === 'clip' && current?.override) || shared;
    // Automatic values belong to one video, so the sliders show the values of the selected video.
    const settings = chosen.automatic ? current?.automatic?.settings[chosen.automatic] : chosen;
    for (const button of presetButtons) button.setAttribute('aria-pressed', String(button.dataset.preset === chosen.preset));
    // Custom keeps the last values from the sliders, so the user can go to a preset and back.
    presetButtons.at(-1).disabled = !(byId('video-scope').value === 'clip' && current ? current.custom : sharedCustom);
    for (const key of keys) {
      byId('video-' + key).disabled = !settings;
      byId('video-' + key).value = (settings || unchanged)[key];
      document.querySelector('output[for="video-' + key + '"]').textContent = settings ? settings[key].toFixed(2) : 'Automatic';
    }
    byId('video-automatic').textContent = !chosen.automatic ? '' : settings ? describeAutomatic(current.automatic, chosen.automatic)
      : 'Each video gets its own values. They show here when the live preview is ready.';
    if (clip) {
      byId('video-clip-note').textContent = clip.settings === JSON.stringify(values(current)) ? '8-second clip with the settings that you see'
        : 'You changed the settings. Apply them again to update this clip.';
    }
    draw();
  }

  function render() {
    byId('video-title').textContent = current?.file.name || 'No video selected';
    renderList();
    showSettings();
    renderControls();
  }

  function importFiles(files) {
    if (active && !loading) return;
    let rejected = 0;
    let added = 0;
    for (const file of files) {
      if (!/\.(mov|mp4)$/i.test(file.name) || !file.size || file.size > 8 * 1024 ** 3 || videos.length >= 100) {
        rejected += 1;
      } else if (!videos.some((item) => item.file.name === file.name && item.file.size === file.size
          && item.file.lastModified === file.lastModified)) {
        videos.push({ file, checked: true, override: null });
        added += 1;
      }
    }
    current ||= videos[0];
    render();
    const note = added + ' videos added.' + (rejected ? ' ' + rejected + ' skipped. Use MP4 or MOV files up to 8 GiB, with at most 100 videos.' : '');
    say(note);
    if (current && !preview && !loading) void openPreview(note + ' ');
  }

  async function discard(id) {
    if (!id) return;
    try {
      const response = await fetch('/api/media/' + id, { method: 'DELETE', headers: { 'X-RLC-Video': '1' } });
      if (response.ok || response.status === 404) results.delete(id);
    } catch {
      // The launcher also removes the session files when it closes.
    }
  }

  function discardClip() {
    const id = clip?.id;
    clip = null;
    byId('video-clip-area').hidden = true;
    byId('video-clip').removeAttribute('src');
    byId('video-clip').load();
    if (id) void discard(id);
  }

  function discardPreview() {
    const id = preview?.id;
    preview = null;
    source.removeAttribute('src');
    source.load();
    picture.hidden = true;
    byId('video-preview-notes').textContent = '';
    discardClip();
    if (id) void discard(id);
  }

  // Shows the settings that an export of this video uses.
  function draw() {
    if (!preview || !drawPicture) return;
    drawPicture(source, values(current), splits[view]);
    picture.hidden = source.readyState < 2;
    if (!source.seeking) byId('video-time').value = source.currentTime;
  }

  function drawWhilePlaying() {
    if (source.paused) return;
    draw();
    requestAnimationFrame(drawWhilePlaying);
  }

  function show(next) {
    view = next;
    for (const button of viewButtons) button.setAttribute('aria-pressed', String(button.dataset.view === view));
    draw();
  }

  function updateSettings(preset) {
    const scope = byId('video-scope');
    // Automatic values fit one video, so a change by hand applies only to that video.
    if (!preset && scope.value === 'shared' && shared.automatic) {
      scope.value = 'clip';
      say('Your change applies only to ' + current.file.name + '. The other videos stay automatic.');
    }
    const automatic = preset?.startsWith('auto-') ? preset.slice(5) : null;
    const clip = scope.value === 'clip' && current;
    const next = automatic ? { preset, automatic } : preset === 'Custom' ? (clip ? current.custom : sharedCustom) : preset ? { preset, ...presets[preset] } : {
      preset: 'Custom',
      ...Object.fromEntries(keys.map((key) => [key, Number(byId('video-' + key).value)])),
    };
    if (clip) current.override = next;
    else shared = next;
    if (next.preset === 'Custom') {
      if (clip) current.custom = next;
      else sharedCustom = next;
    }
    showSettings();
    renderList();
    renderControls();
  }

  async function requestVideo(action, item, correction, signal) {
    const target = item.inJob ? '?' + new URLSearchParams({ job: jobId, item: item.inJob.id }) : '';
    const send = () => fetch('/api/' + action + target, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-RLC-Video': '1',
        'X-RLC-Settings': JSON.stringify(correction),
      },
      body: item.inJob ? null : item.file,
      signal,
    });
    let response = await send();
    // The launcher needs a moment to stop a preview that the user left.
    for (let i = 0; response.status === 409 && i < 25; i += 1) {
      await new Promise((resolve) => { setTimeout(resolve, 200); });
      response = await send();
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Video processing failed.');
    results.add(result.id);
    if (result.automatic) item.automatic = result.automatic;
    return result;
  }

  // The launcher saves in the new folder "redlightcorrector" of the folder that holds the original. A web page cannot
  // see that folder, so the launcher opens a folder window on this computer. The page never sends a path.
  async function ensureOutput(file, signal) {
    const query = new URLSearchParams({ from: file.name, size: file.size, modified: file.lastModified });
    const ask = async (action) => {
      const response = await fetch('/api/output/' + action + '?' + query, { method: 'POST', headers: { 'X-RLC-Video': '1' }, signal });
      if (!response.ok) throw new Error('The folder window did not open.');
      return response.json();
    };
    if ((await ask('check')).folder) return;
    say('Waiting for the folder window. Choose the folder that holds ' + file.name + '. If you do not see the window, press Alt+Tab. Cancel closes it.');
    const { folder, reason } = await ask('choose');
    if (folder) return;
    throw new Error(reason === 'wrong'
      ? 'That folder does not hold ' + file.name + '. Export again and choose the folder that holds your videos. Nothing was exported.'
      : 'No folder was chosen. Nothing was exported.');
  }

  async function operation(work) {
    if (active) return;
    const controller = new AbortController();
    active = controller;
    render();
    try {
      await work(controller.signal);
    } catch (error) {
      say(error.name === 'AbortError' ? 'Stopped.' : error.message || 'The local video operation failed.');
    } finally {
      active = null;
      render();
    }
  }

  function outputName(name, used) {
    let stem = name.replace(/\.(mov|mp4)$/i, '').normalize('NFC')
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').slice(0, 100).toWellFormed().replace(/[ .]+$/, '');
    if (!stem) stem = 'video';
    if (/^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/i.test(stem)) stem = '_' + stem;
    let suffix = 1;
    let output;
    do {
      output = stem + '_corrected' + (suffix === 1 ? '' : '_' + suffix) + '.mp4';
      suffix += 1;
    } while (used.has(output.toLowerCase()));
    used.add(output.toLowerCase());
    return output;
  }

  // A video of the job goes back to the job. Other videos go to the save folder.
  async function saveOutput(name, result, { file, inJob }, signal) {
    const target = inJob ? { job: jobId, item: inJob.id, current: inJob.current }
      : { from: file.name, size: file.size, modified: file.lastModified };
    const response = await fetch('/api/media/' + result.id + '/save?' + new URLSearchParams({ name, date: file.lastModified, ...target }), {
      method: 'POST', headers: { 'X-RLC-Video': '1' }, signal,
    });
    const saved = await response.json();
    if (!response.ok) throw new Error(saved.error);
    if (inJob) inJob.current = saved.current;
    return saved.path;
  }

  function exportVideos(selected) {
    const chosen = selected.map((video) => ({
      video, settings: { ...values(video) }, mode: (video.override || shared).automatic,
    }));
    if (!chosen.length) return;
    const outputList = byId('video-output');
    return operation(async (signal) => {
      const target = byId('video-destination').value === 'folder';
      const used = new Set(Array.from(outputList.querySelectorAll('a[download]'), (link) => link.download.toLowerCase()));
      let done = 0;
      let failed = 0;
      for (const [index, item] of chosen.entries()) {
        signal.throwIfAborted();
        const name = outputName(item.video.file.name, used);
        // Ask before the long encode, so a closed window does not waste it. A closed window stops the run.
        if (target && !item.video.inJob) await ensureOutput(item.video.file, signal);
        say('Exporting ' + (index + 1) + ' of ' + chosen.length + '.');
        const row = document.createElement('li');
        outputList.append(row);
        let result;
        try {
          result = await requestVideo('export', item.video, item.settings, signal);
          const { color, copiedAudio, convertedAudio, omitted } = result.notes;
          const measured = item.mode && item.video.automatic;
          const notes = (measured ? 'Automatic: ' + describeValues(measured.settings[item.mode]) + '. ' + describeAutomatic(measured, item.mode) + ' ' : '') + color + ' Audio: ' + copiedAudio + ' copied, ' + convertedAudio + ' converted. Metadata kept.'
            + (omitted.length ? ' Left out: ' + omitted.join(', ') + '.' : '');
          if (target) {
            const path = await saveOutput(name, result, item.video, signal);
            row.textContent = 'Saved as ' + path + '. ' + notes;
            await discard(result.id);
          } else {
            const link = document.createElement('a');
            link.href = result.download;
            link.download = name;
            link.textContent = 'Download ' + name;
            row.append(link, ' · ' + notes);
          }
          done += 1;
        } catch (error) {
          row.textContent = name + ' · ' + (signal.aborted ? 'Cancelled.' : error.message);
          if (result && signal.aborted) await discard(result.id);
          else if (result) {
            const link = document.createElement('a');
            link.href = result.download;
            link.download = name;
            link.textContent = 'Download instead';
            row.append(' ', link);
          }
          if (signal.aborted) throw error;
          failed += 1;
        }
      }
      say(done + ' videos ' + (target ? 'saved' : 'ready to download') + ', ' + failed + ' failed.');
    });
  }

  async function openJob() {
    byId('video-job').hidden = false;
    byId('video-destination').options[0].textContent = 'Save to the job';
    try {
      const response = await fetch('/api/job/files?' + new URLSearchParams({ job: jobId, kind: 'video' }));
      const job = await response.json();
      if (!response.ok) throw new Error(job.error);
      const missing = job.items.filter((item) => item.missing).length;
      byId('video-job-name').textContent = 'Job: ' + job.name + (missing ? ' · ' + missing + ' files not found' : '');
      for (const { id, name, current: file, size, modified } of job.items.filter((item) => !item.missing)) {
        // Most videos of a job do not need a correction, so the user checks them.
        videos.push({ file: { name, size, lastModified: modified }, inJob: { id, current: file }, checked: false, override: null });
      }
      current ||= videos[0];
      render();
      const note = videos.length ? 'Check the videos that need a correction. The originals do not change.' : 'This job has no videos.';
      say(note);
      if (current) void openPreview(note + ' ');
    } catch (error) {
      byId('video-job-name').textContent = error.message;
    }
  }

  byId('video-files').onchange = ({ target }) => {
    importFiles(target.files);
    target.value = '';
  };
  window.addEventListener('dragover', (event) => {
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = active && !loading ? 'none' : 'copy';
    document.documentElement.classList.toggle('dragging-photos', !active || loading);
  });
  window.addEventListener('dragleave', (event) => {
    if (!event.relatedTarget) document.documentElement.classList.remove('dragging-photos');
  });
  window.addEventListener('drop', (event) => {
    document.documentElement.classList.remove('dragging-photos');
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    importFiles(event.dataTransfer.files);
  });
  byId('video-all').onclick = () => {
    for (const video of videos) video.checked = true;
    render();
  };
  byId('video-none').onclick = () => {
    for (const video of videos) video.checked = false;
    render();
  };
  byId('video-clear').onclick = () => operation(async () => {
    discardPreview();
    await Promise.all([...results].map(discard));
    videos.length = 0;
    current = null;
    byId('video-output').replaceChildren();
    byId('video-scope').value = 'shared';
    byId('video-start').value = '0';
    say('Videos cleared.');
  });
  window.addEventListener('beforeunload', (event) => {
    if (active && !loading) event.preventDefault();
  });
  byId('video-cancel').onclick = () => active?.abort();
  byId('video-scope').onchange = showSettings;
  for (const button of presetButtons) button.onclick = () => updateSettings(button.dataset.preset);
  byId('video-reset').onclick = () => {
    if (current) current.override = null;
    render();
  };
  for (const key of keys) byId('video-' + key).oninput = () => updateSettings();
  // Selecting a video loads its live preview. A new selection stops the one that loads.
  async function openPreview(note = '') {
    const mine = turn += 1;
    if (active) {
      if (!loading) return;
      active.abort();
      await running;
      if (mine !== turn || active) return;
    }
    loading = true;
    running = operation((signal) => loadPreview(note, signal)).finally(() => { loading = false; });
  }

  async function loadPreview(note, signal) {
    discardPreview();
    if (!drawPicture) throw new Error('The preview needs WebGL. Switch on graphics acceleration in the browser settings. Exports still work.');
    say(note + 'Preparing the live preview.');
    // The first preview also measures the video, so all automatic presets show without a wait.
    const found = await requestVideo('preview', current, {
      start: Number(byId('video-start').value), ...(current.automatic ? {} : { automatic: 'Natural' }),
    }, signal);
    signal.throwIfAborted();
    preview = found;
    byId('video-start').value = String(found.start);
    byId('video-start').max = String(Math.floor(found.duration * 10) / 10);
    source.src = found.original;
    await new Promise((resolve, reject) => {
      // Another selection removes the source, and then the video tells nothing.
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
      source.onloadeddata = resolve;
      source.onerror = () => reject(new Error('The browser cannot play the preview.'));
    });
    byId('video-time').max = source.duration;
    byId('video-preview-notes').textContent = 'From ' + preview.start.toFixed(1) + ' seconds. ' + preview.notes.color
      + ' Changes show immediately. Press C to switch between original and corrected.';
    say(note + 'Live preview ready.');
  }

  byId('video-preview').onclick = () => { void openPreview(); };
  byId('video-start').onchange = () => { if (current) void openPreview(); };
  byId('video-make-clip').onclick = () => operation(async (signal) => {
    say('Making the 8-second clip.');
    const settings = { ...values(current) };
    const { start } = preview;
    const made = await requestVideo('clip', current, { ...settings, start }, signal);
    source.pause();
    discardClip();
    clip = { id: made.id, settings: JSON.stringify(settings) };
    byId('video-clip').src = made.corrected;
    byId('video-clip-area').hidden = false;
    say('The 8-second clip is ready below the live preview. It is not saved.');
  });
  byId('video-clip').onerror = () => say('This browser cannot play the clip. An HDR clip needs HEVC support in the browser. Exports still work.');
  byId('video-play').onclick = () => {
    if (source.paused) source.play().catch(() => say('The browser did not start the preview. Click Play again.'));
    else source.pause();
  };
  source.onplay = () => {
    byId('video-play').textContent = 'Pause';
    drawWhilePlaying();
  };
  source.onpause = () => {
    byId('video-play').textContent = 'Play';
    draw();
  };
  source.onseeked = draw;
  byId('video-time').oninput = (event) => { source.currentTime = Number(event.target.value); };
  for (const button of viewButtons) button.onclick = () => show(button.dataset.view);
  // Drag on the picture to move the line between the two halves.
  picture.onpointermove = picture.onpointerdown = (event) => {
    if (view !== 'split' || !event.buttons) return;
    const { left, width } = picture.getBoundingClientRect();
    splits.split = Math.min(0.98, Math.max(0.02, (event.clientX - left) / width));
    draw();
  };
  window.addEventListener('keydown', (event) => {
    if (event.key.toLowerCase() !== 'c' || event.ctrlKey || event.altKey || event.metaKey || !preview || event.target.matches('select, [type=number]')) return;
    show(view === 'corrected' ? 'original' : 'corrected');
  });
  byId('video-export').onclick = () => exportVideos(videos.filter((video) => video.checked));
  byId('video-export-one').onclick = () => exportVideos([current]);
  show(view);
  render();
  if (jobId) void openJob();
})();
