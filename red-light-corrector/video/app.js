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
  const videos = [];
  const results = new Set();
  const panes = [byId('video-original'), byId('video-corrected')];
  const list = byId('videos');
  let current;
  let preview;
  let active;
  const jobId = new URLSearchParams(location.search).get('job');
  let shared = { preset: 'Natural', ...presets.Natural };
  byId('video-app').hidden = false;

  function say(message) {
    byId('video-status').textContent = message;
  }

  function values(video) {
    return video?.override || shared;
  }

  function renderControls() {
    const busy = Boolean(active);
    const checked = videos.some((video) => video.checked);
    for (const id of ['video-files', 'video-settings', 'video-destination', 'video-start']) byId(id).disabled = busy;
    for (const id of ['video-all', 'video-none', 'video-clear']) byId(id).disabled = busy || !videos.length;
    byId('video-preview').disabled = busy || !current;
    byId('video-export').disabled = busy || !checked;
    byId('video-cancel').disabled = !busy;
    byId('video-play').disabled = busy || !preview;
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
      box.disabled = Boolean(active);
      box.setAttribute('aria-label', 'Check ' + item.file.name);
      box.onchange = () => {
        item.checked = box.checked;
        renderControls();
      };
      const open = document.createElement('button');
      open.type = 'button';
      open.disabled = Boolean(active);
      open.textContent = item.file.name + (item.override ? ' · Override' : '');
      open.setAttribute('aria-current', String(item === current));
      open.onclick = () => {
        if (item !== current) {
          discardPreview();
          current = item;
          byId('video-start').value = '0';
        }
        render();
      };
      row.append(box, open);
      list.append(row);
    }
  }

  function showSettings() {
    const item = byId('video-scope').value === 'clip' ? current : null;
    const settings = values(item);
    byId('video-preset').value = settings.preset;
    for (const key of keys) {
      byId('video-' + key).value = settings[key];
      document.querySelector('output[for="video-' + key + '"]').textContent = settings[key].toFixed(2);
    }
  }

  function render() {
    byId('video-title').textContent = current?.file.name || 'No video selected';
    renderList();
    showSettings();
    renderControls();
  }

  function importFiles(files) {
    if (active) return;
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
    say(added + ' videos added.' + (rejected ? ' ' + rejected + ' skipped. Use MP4 or MOV files up to 8 GiB, with at most 100 videos.' : ''));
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

  function discardPreview() {
    const id = preview?.id;
    preview = null;
    for (const video of panes) {
      video.removeAttribute('src');
      video.load();
      video.hidden = true;
    }
    byId('video-preview-notes').textContent = '';
    if (id) void discard(id);
  }

  function updateSettings(preset) {
    const next = preset ? { preset, ...presets[preset] } : {
      preset: 'Custom',
      ...Object.fromEntries(keys.map((key) => [key, Number(byId('video-' + key).value)])),
    };
    if (byId('video-scope').value === 'clip' && current) current.override = next;
    else shared = next;
    showSettings();
    if (preview) byId('video-preview-notes').textContent = 'Settings changed. Preview again to compare them.';
    renderList();
    renderControls();
  }

  async function requestVideo(action, item, correction, signal) {
    const target = item.inJob ? '?' + new URLSearchParams({ job: jobId, item: item.inJob.id }) : '';
    const response = await fetch('/api/' + action + target, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-RLC-Video': '1',
        'X-RLC-Settings': JSON.stringify(correction),
      },
      body: item.inJob ? null : item.file,
      signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Video processing failed.');
    results.add(result.id);
    return result;
  }

  // The launcher opens a folder window on this computer. The page never sends a path.
  async function outputState() {
    const response = await fetch('/api/output');
    if (!response.ok) throw new Error('The launcher did not answer.');
    return response.json();
  }

  function showOutput({ folder, fixed }) {
    byId('video-folder').textContent = folder ? 'Save folder: ' + folder : 'Save folder: not chosen yet. The app asks before the first export.';
    byId('video-folder-change').hidden = fixed;
  }

  // Returns the folder, or null if the user closed the folder window.
  async function chooseOutput(signal) {
    const response = await fetch('/api/output/choose', { method: 'POST', headers: { 'X-RLC-Video': '1' }, signal });
    if (!response.ok) throw new Error('The folder window did not open.');
    const state = await response.json();
    if (state.folder) showOutput(state);
    return state.folder;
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
    const target = inJob ? { job: jobId, item: inJob.id, current: inJob.current } : {};
    const response = await fetch('/api/media/' + result.id + '/save?' + new URLSearchParams({ name, date: file.lastModified, ...target }), {
      method: 'POST', headers: { 'X-RLC-Video': '1' }, signal,
    });
    const saved = await response.json();
    if (!response.ok) throw new Error(saved.error);
    if (inJob) inJob.current = saved.current;
    return saved.path;
  }

  function exportChecked() {
    const chosen = videos.filter((video) => video.checked).map((video) => ({
      video, settings: { ...values(video) },
    }));
    if (!chosen.length) return;
    const outputList = byId('video-output');
    return operation(async (signal) => {
      const target = byId('video-destination').value === 'folder';
      // Ask before the long encode, so a closed window does not waste it.
      if (target && chosen.some((item) => !item.video.inJob) && !(await outputState()).folder && !(await chooseOutput(signal))) {
        say('No folder was chosen. Nothing was exported.');
        return;
      }
      const used = new Set(Array.from(outputList.querySelectorAll('a[download]'), (link) => link.download.toLowerCase()));
      let done = 0;
      let failed = 0;
      for (const [index, item] of chosen.entries()) {
        signal.throwIfAborted();
        const name = outputName(item.video.file.name, used);
        say('Exporting ' + (index + 1) + ' of ' + chosen.length + '.');
        const row = document.createElement('li');
        outputList.append(row);
        let result;
        try {
          result = await requestVideo('export', item.video, item.settings, signal);
          const { color, copiedAudio, convertedAudio, omitted } = result.notes;
          const notes = color + ' Audio: ' + copiedAudio + ' copied, ' + convertedAudio + ' converted. Metadata kept.'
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
    byId('photo-link').href = 'index.html?job=' + encodeURIComponent(jobId);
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
      say(videos.length ? 'Check the videos that need a correction. The originals do not change.' : 'This job has no videos.');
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
    event.dataTransfer.dropEffect = active ? 'none' : 'copy';
    document.documentElement.classList.toggle('dragging-photos', !active);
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
  byId('video-cancel').onclick = () => active?.abort();
  byId('video-scope').onchange = showSettings;
  byId('video-preset').onchange = (event) => updateSettings(event.target.value);
  byId('video-reset').onclick = () => {
    if (current) current.override = null;
    if (preview) byId('video-preview-notes').textContent = 'Settings changed. Preview again to compare them.';
    render();
  };
  for (const key of keys) byId('video-' + key).oninput = () => updateSettings();
  byId('video-preview').onclick = () => operation(async (signal) => {
    discardPreview();
    say('Preparing previews.');
    preview = await requestVideo('preview', current, { ...values(current), start: Number(byId('video-start').value) }, signal);
    for (const [index, key] of ['original', 'corrected'].entries()) {
      panes[index].src = preview[key];
      panes[index].hidden = false;
    }
    byId('video-preview-notes').textContent = 'From ' + preview.start.toFixed(1) + ' seconds. ' + preview.notes.color;
    say('Preview ready.');
  });
  byId('video-play').onclick = async () => {
    if (!preview) return;
    for (const video of panes) video.currentTime = 0;
    const playback = await Promise.allSettled(panes.map((video) => video.play()));
    if (playback.some((result) => result.status === 'rejected')) say('Use the video controls to start playback.');
  };
  byId('video-export').onclick = exportChecked;
  outputState().then(showOutput, () => {});
  byId('video-folder-change').onclick = () => operation(async (signal) => {
    if (await chooseOutput(signal)) say('The save folder changed.');
  });
  render();
  if (jobId) void openJob();
})();
