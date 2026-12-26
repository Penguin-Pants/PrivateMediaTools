'use strict';

(() => {
  const byId = (id) => document.getElementById(id);
  const controls = ['exposure', 'warmth', 'saturation', 'contrast'];
  const state = { photos: [], checked: new Set(), current: null, serial: 0, busy: null, preview: null };
  const urls = new Set();
  const emptySettings = () => RlcPresets.adjustments();
  const prefs = RlcPresets.load({ getItem: (key) => localStorage.getItem(key) });
  const settings = prefs.value;
  const workerURLs = new Map();
  let serialQueue = Promise.resolve();
  let previewTimer;
  let correctedURL;
  let lastExport = null;
  let unsaved = false; // adjustments that are not exported yet
  // The launcher can save files with their dates. A page that was opened from disk cannot.
  // Returns { folder, fixed }, or null without the launcher.
  const launcherOutput = location.protocol === 'file:' ? Promise.resolve(null)
    : fetch('api/output').then((response) => (response.ok ? response.json() : null)).catch(() => null);

  // The launcher saves in the new folder "redlightcorrector" of the folder that holds the original. A web page cannot
  // see that folder, so the launcher opens a folder window on this computer. The page never sends a path.
  async function ensureOutput(file, signal) {
    const query = new URLSearchParams({ from: file.name, size: file.size, modified: file.lastModified });
    const ask = async (action) => {
      const response = await fetch('api/output/' + action + '?' + query, { method: 'POST', headers: { 'X-RLC-Video': '1' }, signal });
      if (!response.ok) throw new Error('The folder window did not open.');
      return response.json();
    };
    if ((await ask('check')).folder) return;
    sayExport('Waiting for the folder window. Choose the folder that holds ' + file.name + '. If you do not see the window, press Alt+Tab. Cancel closes it.');
    const { folder, reason } = await ask('choose');
    if (folder) return;
    throw new Error(reason === 'wrong'
      ? 'That folder does not hold ' + file.name + '. Retry and choose the folder that holds your photos. Nothing was saved.'
      : 'No folder was chosen. Nothing was saved.');
  }

  const jobId = location.protocol === 'file:' ? null : new URLSearchParams(location.search).get('job');
  const jobFiles = []; // photos of the job that are not imported yet

  function objectURL(blob) {
    const url = URL.createObjectURL(blob);
    urls.add(url);
    return url;
  }

  function revoke(url) {
    if (url && urls.delete(url)) URL.revokeObjectURL(url);
  }

  function say(message) {
    byId('status').textContent = message;
  }

  function savedPreferences(message) {
    const saved = RlcPresets.save({ setItem: (...args) => localStorage.setItem(...args) }, settings);
    byId('preset-status').textContent = saved ? message : 'Preferences are available for this session only.';
  }

  function runWorker(message, signal) {
    const task = serialQueue.then(() => {
      signal?.throwIfAborted();
      if (!globalThis.RlcWorkerSource) throw new Error('App worker is missing. Prepare the offline package first.');
      const isHeic = /\.hei[cf]$/i.test(message.file.name);
      if (!workerURLs.has(isHeic)) {
        const decoder = isHeic ? globalThis.RlcDecoderSource || '' : '';
        workerURLs.set(isHeic, objectURL(new Blob([decoder, '\n;\n', RlcWorkerSource], { type: 'text/javascript' })));
      }
      const worker = new Worker(workerURLs.get(isHeic));
      let timeout;
      let abort;
      return new Promise((resolve, reject) => {
        abort = () => reject(new DOMException('Cancelled', 'AbortError'));
        signal?.addEventListener('abort', abort, { once: true });
        worker.onmessage = ({ data }) => {
          if (data.error) reject(new Error(data.error));
          else resolve(data.result);
        };
        worker.onerror = () => reject(new Error('The image worker could not run.'));
        timeout = setTimeout(() => reject(new Error('Photo processing timed out.')), 120000);
        worker.postMessage(message);
      }).finally(() => {
        clearTimeout(timeout);
        signal?.removeEventListener('abort', abort);
        worker.terminate();
      });
    });
    serialQueue = task.catch(() => {});
    return task;
  }

  function fileState(photo) {
    return ({ pending: 'Waiting', running: 'Analyzing', ready: photo.recipes
      ? photo.recipes[photo.mode].confidence + ' confidence' : 'Ready',
    failed: 'Failed. ' + (photo.error || ''), cancelled: 'Cancelled' })[photo.status];
  }

  function list() {
    const node = byId('photos');
    const active = document.activeElement?.dataset?.focusKey;
    byId('select-all').disabled = byId('select-none').disabled = state.photos.length === 0;
    node.replaceChildren();
    for (const photo of state.photos) {
      if (byId('filter').checked && photo.recipes?.[photo.mode].confidence !== 'Low') continue;
      const row = document.createElement('li');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = state.checked.has(photo.id);
      box.setAttribute('aria-label', 'Check ' + photo.label);
      box.dataset.focusKey = 'check-' + photo.id;
      box.onchange = () => box.checked ? state.checked.add(photo.id) : state.checked.delete(photo.id);
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('aria-current', String(state.current === photo));
      button.dataset.focusKey = 'photo-' + photo.id;
      const icon = document.createElement(photo.thumbURL ? 'img' : 'span');
      if (photo.thumbURL) {
        icon.src = photo.thumbURL;
        icon.alt = '';
        icon.loading = 'lazy';
      } else icon.className = 'thumb-placeholder';
      const label = document.createElement('span');
      label.className = 'file-name';
      label.textContent = photo.label;
      const status = document.createElement('span');
      status.className = 'file-status';
      status.dataset.status = photo.status;
      status.textContent = fileState(photo);
      label.append(status);
      button.append(icon, label);
      button.onclick = () => select(photo);
      row.append(box, button);
      node.append(row);
    }
    if (active) node.querySelector('[data-focus-key="' + active + '"]')?.focus({ preventScroll: true });
  }

  function setImage(element, url) {
    element.hidden = !url;
    if (url) element.src = url;
    else element.removeAttribute('src');
  }

  function updateOutputs() {
    for (const key of controls) document.querySelector('output[for="' + key + '"]').textContent = Number(byId(key).value).toFixed(2);
  }

  function readManual() {
    return RlcPresets.adjustments(Object.fromEntries(controls.map((key) => [key, byId(key).value])));
  }

  function showManual(manual) {
    for (const key of controls) byId(key).value = manual[key];
    updateOutputs();
  }

  function showConfidence(photo) {
    const mode = byId('mode').value;
    const recipe = photo?.recipes?.[mode];
    byId('confidence').textContent = recipe
      ? mode + ' automatic confidence: ' + recipe.confidence + '. ' + recipe.reasons.join(' ')
        + (mode === 'Aggressive' ? ' Colors may look invented and artifacts may increase.' : '')
      : '';
  }

  function select(photo) {
    state.current = photo;
    byId('photo-title').textContent = photo?.label || 'No photo selected';
    if (photo) byId('mode').value = photo.mode;
    showManual(photo?.manual || emptySettings());
    setImage(byId('original'), photo?.url);
    byId('color-warning').textContent = photo?.warnings?.join(' ') || '';
    list();
    updatePreview(true);
  }

  function updatePreview(clear = false) {
    clearTimeout(previewTimer);
    state.preview?.abort();
    state.preview = null;
    showConfidence(state.current);
    byId('clipping').textContent = '';
    if (clear) {
      setImage(byId('corrected'), null);
      revoke(correctedURL);
      correctedURL = null;
    }
    const photo = state.current;
    if (!photo?.original) return;
    const mode = byId('mode').value;
    const controller = new AbortController();
    state.preview = controller;
    previewTimer = setTimeout(async () => {
      try {
        const source = new File([photo.original], 'preview.png', { type: 'image/png' });
        const { preview, clipping } = await runWorker({
          action: 'preview', file: source, recipe: photo.recipes[mode], manual: readManual(),
        }, controller.signal);
        if (controller.signal.aborted) return;
        const next = objectURL(preview);
        setImage(byId('corrected'), next);
        revoke(correctedURL);
        correctedURL = next;
        byId('clipping').textContent = clipping > 0.025 ? 'Current adjustments clip detail in some pixels.' : '';
      } catch (error) {
        if (error.name !== 'AbortError') byId('clipping').textContent = 'Preview failed. ' + error.message;
      }
    }, 110);
  }

  function begin(count) {
    const controller = new AbortController();
    state.busy = controller;
    byId('progress').hidden = false;
    byId('progress').max = Math.max(1, count);
    byId('progress').value = 0;
    for (const id of ['folder', 'files', 'clear', 'save-folder', 'save-zip', 'retry', 'retry-export', 'job-next']) byId(id).disabled = true;
    byId('cancel').disabled = false;
    return controller;
  }

  function end() {
    state.busy = null;
    for (const id of ['folder', 'files', 'clear', 'save-folder', 'save-zip', 'job-next']) byId(id).disabled = false;
    byId('cancel').disabled = true;
    byId('retry').disabled = !state.photos.some((photo) => ['pending', 'failed', 'cancelled'].includes(photo.status));
    const retry = byId('retry-export');
    retry.hidden = !lastExport?.jobs.some((job) => ['failed', 'pending', 'cancelled'].includes(job.status));
    retry.disabled = retry.hidden;
  }

  async function analyze(photos, note = '') {
    if (!photos.length) {
      say(note || 'No new supported photos.');
      return;
    }
    const controller = begin(photos.length);
    let processed = 0;
    let failures = 0;
    try {
      for (const photo of photos) {
        if (controller.signal.aborted) break;
        photo.status = 'running';
        list();
        say('Analyzing ' + (processed + 1) + ' of ' + photos.length + '.');
        try {
          const result = await runWorker({ action: 'analyze', file: photo.file }, controller.signal);
          Object.assign(photo, result, { status: 'ready', url: objectURL(result.original), thumbURL: objectURL(result.thumbnail) });
          if (!state.current || state.current === photo) select(photo);
        } catch (error) {
          photo.status = error.name === 'AbortError' ? 'cancelled' : 'failed';
          photo.error = error.message;
          if (photo.status === 'failed') failures += 1;
        }
        byId('progress').value = ++processed;
        list();
      }
    } finally {
      say((controller.signal.aborted ? 'Analysis cancelled.' : 'Analysis complete.') + ' '
        + processed + ' processed, ' + failures + ' failed.' + (note ? ' ' + note : ''));
      end();
    }
  }

  function importFiles(files, folder) {
    if (state.busy) return;
    const existing = new Set(state.photos.map((photo) => photo.key));
    const pending = [];
    const batchKey = folder ? ++state.serial : 'files';
    let others = 0;
    let overflow = 0;
    for (const file of Array.from(files).sort((a, b) => (a.webkitRelativePath || a.name).localeCompare(b.webkitRelativePath || b.name))) {
      if (!/\.(hei[cf]|jpe?g|png)$/i.test(file.name)) {
        others += 1;
        continue;
      }
      const label = file.inJob?.label || file.webkitRelativePath || file.name;
      const key = JSON.stringify([batchKey, label, file.size, file.lastModified]);
      if (existing.has(key)) continue;
      if (state.photos.length >= 100) {
        overflow += 1;
        continue;
      }
      existing.add(key);
      const photo = { id: ++state.serial, key, file, label, status: 'pending', mode: settings.mode, manual: emptySettings() };
      state.photos.push(photo);
      pending.push(photo);
    }
    list();
    const notes = [];
    if (others) notes.push(others + ' unsupported files skipped.');
    if (overflow) notes.push(overflow + ' photos exceeded the 100-photo limit.');
    void analyze(pending, notes.join(' '));
  }

  function scoped(scope) {
    if (scope === 'batch' || scope === 'all') return state.photos;
    if (scope === 'selected') return state.photos.filter((photo) => state.checked.has(photo.id));
    return state.current ? [state.current] : [];
  }

  function applyAdjustments(reset) {
    const targets = scoped(byId('scope').value);
    if (!targets.length) {
      say('Choose photos for these adjustments.');
      return;
    }
    const manual = reset ? emptySettings() : readManual();
    for (const photo of targets) {
      photo.manual = manual;
      if (!reset) photo.mode = byId('mode').value;
    }
    unsaved ||= !reset;
    if (targets.includes(state.current)) showManual(manual);
    list();
    updatePreview();
    say((reset ? 'Reset adjustments on ' : 'Applied adjustments to ') + targets.length + ' photos.');
  }

  function logExport(job, status, detail = '') {
    job.status = status;
    if (!job.row) {
      job.row = document.createElement('li');
      byId('export-log').append(job.row);
    }
    job.row.dataset.status = status;
    job.row.textContent = job.name + ' · ' + status + (detail ? ' · ' + detail : '');
  }

  async function createDestination(root) {
    const name = 'Red Light Corrector ' + crypto.randomUUID();
    const directory = await root.getDirectoryHandle(name, { create: true });
    for await (const entry of directory.keys()) {
      if (entry) throw new Error('The output folder is not empty. Use ZIP instead.');
    }
    return directory;
  }

  async function saveFile(destination, name, blob) {
    for await (const entry of destination.keys()) {
      if (entry.toLowerCase() === name.toLowerCase()) throw new Error('A destination file already exists.');
    }
    const handle = await destination.getFileHandle(name, { create: true });
    if ((await handle.getFile()).size) throw new Error('A destination file already exists.');
    const stream = await handle.createWritable({ mode: 'exclusive' });
    try {
      await stream.write(blob);
      await stream.close();
    } catch (error) {
      await stream.abort().catch(() => {});
      throw error;
    }
  }

  // A photo of the job goes back to the job. Other photos go to the save folder.
  async function saveWithDate(job, blob, date, signal) {
    const { inJob } = job.photo.file;
    const target = inJob ? { job: jobId, item: inJob.id, current: inJob.current, ...(job.extra && { extra: 1 }), ...(!job.size && { boxes: 1 }) } : {};
    const { file } = job.photo;
    const source = inJob ? {} : { from: file.name, size: file.size, modified: file.lastModified };
    const response = await fetch('api/save?' + new URLSearchParams({ name: job.name, date, ...source, ...target }), {
      method: 'POST', headers: { 'X-RLC-Video': '1' }, body: blob, signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    if (inJob) inJob.current = result.current;
    return result.path;
  }

  // The export panel is below the photos, so it shows the progress next to its buttons too.
  function sayExport(message) {
    say(message);
    byId('export-status').textContent = message;
    byId('export-activity').hidden = false;
  }

  function showExport(message, done, count) {
    sayExport(message);
    byId('export-progress').max = count;
    byId('export-progress').value = byId('progress').value = done;
  }

  function clearDownloads() {
    for (const { dataset } of byId('downloads').children) revoke(dataset.url);
    byId('downloads').replaceChildren();
    byId('export-activity').hidden = true;
  }

  function downloadButton(text) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'primary';
    button.textContent = text;
    byId('downloads').append(button);
    return button;
  }

  function offerDownload({ volume, jobs }, part) {
    const button = downloadButton('Download ZIP ' + part);
    const url = objectURL(volume.finish());
    button.dataset.url = url;
    button.onclick = () => {
      const link = document.createElement('a');
      link.href = url;
      link.download = 'red-light-corrected-' + String(part).padStart(2, '0') + '.zip';
      document.body.append(link);
      link.click();
      link.remove();
      for (const job of jobs) logExport(job, 'handed off to Chrome', job.notes);
    };
  }

  // A ZIP that was not downloaded is work that the user can lose, like an adjustment that was not exported.
  const canLoseWork = () => unsaved
    || Boolean(lastExport?.jobs.some((job) => job.status !== 'saved' && job.status !== 'handed off to Chrome'));

  function planExport() {
    const photos = scoped(byId('export-scope').value).filter((photo) => photo.status === 'ready');
    const modes = Array.from(document.querySelectorAll('[name="export-mode"]:checked'), (element) => element.value);
    const type = byId('format').value;
    const size = Number(byId('size').value);
    const used = new Set();
    return photos.flatMap((photo) => modes.map((mode, index) => ({
      extra: index > 0, status: 'pending', photo, recipe: photo.recipes[mode], manual: { ...photo.manual }, type, size,
      name: RlcZip.filename(photo.file.name, mode, type, used),
    })));
  }

  async function performExport(plan, jobs, chooseFolder = false) {
    const controller = begin(jobs.length);
    const { signal } = controller;
    byId('export-progress').value = 0;
    const zips = []; // each { volume, jobs }. The user gets them together, when the last photo is done.
    const toZip = !plan.direct;
    const waiting = toZip ? downloadButton('Download ZIP') : null;
    if (waiting) waiting.disabled = true;
    const doing = toZip ? 'Making the ZIP: photo ' : 'Preparing output ';
    try {
      const launcher = await launcherOutput;
      if (chooseFolder && !launcher) {
        if (!window.showDirectoryPicker) throw new Error('Folder saving is unavailable in this context. Use Export ZIP.');
        const root = await window.showDirectoryPicker({ mode: 'readwrite' });
        signal.throwIfAborted();
        plan.destination = await createDestination(root);
      }
      for (const [index, job] of jobs.entries()) {
        if (signal.aborted) break;
        // A closed window stops the run. This photo and the next ones stay incomplete, so Retry can finish them.
        if (plan.direct && launcher && !job.photo.file.inJob) await ensureOutput(job.photo.file, signal);
        logExport(job, 'Rendering');
        showExport(doing + (index + 1) + ' of ' + jobs.length + '.', index, jobs.length);
        try {
          const { blob, warnings, taken } = await runWorker({
            action: 'export', file: job.photo.file, fingerprint: job.photo.fingerprint,
            recipe: job.recipe, manual: job.manual, type: job.type, size: job.size,
          }, signal);
          signal.throwIfAborted();
          job.notes = warnings.join(' ');
          const date = taken ?? job.photo.file.lastModified;
          if (plan.direct && launcher) {
            const path = await saveWithDate(job, blob, date, signal);
            logExport(job, 'saved', [path, job.notes].filter(Boolean).join(' · '));
          } else if (plan.destination) {
            await saveFile(plan.destination, job.name, blob);
            logExport(job, 'saved', ('The file date is the export date. ' + job.notes).trim());
          } else {
            if (!zips.at(-1)?.volume.fits(job.name, blob)) zips.push({ volume: new RlcZip.Volume(), jobs: [] });
            const zip = zips.at(-1);
            await zip.volume.add(job.name, blob, date);
            signal.throwIfAborted();
            zip.jobs.push(job);
            logExport(job, 'in the ZIP', job.notes);
          }
        } catch (error) {
          logExport(job, error.name === 'AbortError' ? 'cancelled' : 'failed', error.message);
        }
        byId('progress').value = byId('export-progress').value = index + 1;
      }
      signal.throwIfAborted();
      const ready = zips.filter((zip) => zip.jobs.length);
      waiting?.remove();
      for (const zip of ready) offerDownload(zip, plan.part++);
      const failed = jobs.filter((job) => job.status === 'failed').length;
      showExport('Export run complete. ' + failed + ' outputs failed.' + (ready.length > 1 ? ' Download all ' + ready.length + ' ZIP files.'
        : ready.length ? ' The ZIP is ready to download.' : ''), jobs.length, jobs.length);
    } catch (error) {
      waiting?.remove();
      for (const job of zips.flatMap((zip) => zip.jobs)) logExport(job, signal.aborted ? 'cancelled' : 'failed', error.message);
      sayExport(error.name === 'AbortError' ? 'Export cancelled.' : 'Export could not start or finish. ' + error.message);
    } finally {
      unsaved = false;
      end();
    }
  }

  function startExport(direct) {
    if (state.busy) return;
    const jobs = planExport();
    if (!jobs.length) {
      say('Select at least one ready photo and one output mode.');
      return;
    }
    byId('export-log').replaceChildren();
    clearDownloads();
    lastExport = { jobs, part: 1, destination: null, direct };
    void performExport(lastExport, jobs, direct);
  }

  const jobBatch = 100; // the same limit as for an import

  async function openJob() {
    byId('job').hidden = byId('job-help').hidden = false;
    byId('save-folder').textContent = 'Save to job';
    byId('export-scope').value = 'selected'; // most photos of a job do not need a correction
    try {
      const response = await fetch('api/job/files?' + new URLSearchParams({ job: jobId, kind: 'photo' }));
      const job = await response.json();
      if (!response.ok) throw new Error(job.error);
      const missing = job.items.filter((item) => item.missing).length;
      byId('job-name').textContent = 'Job: ' + job.name + (missing ? ' · ' + missing + ' files not found' : '');
      jobFiles.push(...job.items.filter((item) => !item.missing));
      await nextJobPhotos();
    } catch (error) {
      byId('job-name').textContent = error.message;
    }
  }

  async function nextJobPhotos() {
    const { signal } = begin(1);
    const batch = jobFiles.splice(0, jobBatch);
    const files = [];
    let failed = 0;
    for (const [index, { id, name, current, modified }] of batch.entries()) {
      say('Opening ' + (index + 1) + ' of ' + batch.length + ' photos of the job.');
      try {
        const response = await fetch('api/job/file?' + new URLSearchParams({ job: jobId, item: id }), { signal });
        if (!response.ok) throw new Error('The photo could not be opened.');
        const file = new File([await response.blob()], name, { lastModified: modified });
        // The photo is the input of the correction. Two versions can have the same one.
        const saved = current.split('/').pop();
        file.inJob = { id, current, label: saved === name ? name : name + ' (saved as ' + saved + ')' };
        files.push(file);
      } catch {
        if (signal.aborted) {
          jobFiles.unshift(...batch.slice(index));
          break;
        }
        failed += 1;
      }
    }
    end();
    byId('job-next').hidden = !jobFiles.length;
    byId('job-next').textContent = 'Next ' + Math.min(jobFiles.length, jobBatch) + ' of ' + jobFiles.length + ' photos';
    if (files.length && state.photos.length + files.length > jobBatch) clearPhotos();
    importFiles(files, false);
    if (failed) byId('job-name').textContent += ' · ' + failed + ' photos could not be opened';
  }

  function refreshPresets() {
    const select = byId('presets');
    select.replaceChildren();
    for (const preset of settings.presets) select.add(new Option(preset.name, preset.name));
    byId('load-preset').disabled = byId('delete-preset').disabled = !settings.presets.length;
  }

  for (const id of ['folder', 'files']) {
    byId(id).addEventListener('change', ({ target }) => {
      importFiles(target.files, id === 'folder');
      target.value = '';
    });
  }
  window.addEventListener('dragover', (event) => {
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = state.busy ? 'none' : 'copy';
    document.documentElement.classList.toggle('dragging-photos', !state.busy);
  });
  window.addEventListener('dragleave', (event) => {
    if (!event.relatedTarget) document.documentElement.classList.remove('dragging-photos');
  });
  window.addEventListener('drop', (event) => {
    document.documentElement.classList.remove('dragging-photos');
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    if (!state.busy) importFiles(event.dataTransfer.files, false);
  });
  const mayClear = () => !canLoseWork() || confirm('Some adjustments are not exported yet. Remove these photos and their adjustments from the page?');
  byId('job-next').onclick = () => {
    if (state.photos.length + Math.min(jobFiles.length, jobBatch) <= jobBatch || mayClear()) void nextJobPhotos();
  };
  byId('clear').onclick = () => {
    if (!state.busy && mayClear()) clearPhotos();
  };
  function clearPhotos() {
    for (const photo of state.photos) {
      revoke(photo.url);
      revoke(photo.thumbURL);
    }
    state.photos = [];
    state.checked.clear();
    lastExport = null;
    unsaved = false;
    byId('export-log').replaceChildren();
    clearDownloads();
    byId('progress').hidden = true;
    select(null);
    end();
    say('Photos cleared.');
  }
  byId('cancel').onclick = () => state.busy?.abort();
  byId('retry').onclick = () => {
    if (state.busy) return;
    const unfinished = state.photos.filter((photo) => ['pending', 'failed', 'cancelled'].includes(photo.status));
    if (unfinished.length) void analyze(unfinished);
  };
  byId('retry-export').onclick = () => {
    if (state.busy || !lastExport) return;
    const jobs = lastExport.jobs.filter((job) => ['failed', 'pending', 'cancelled'].includes(job.status));
    if (jobs.length) void performExport(lastExport, jobs, lastExport.direct && !lastExport.destination);
  };
  byId('filter').onchange = list;
  byId('select-all').onclick = () => {
    for (const photo of state.photos) state.checked.add(photo.id);
    list();
  };
  byId('select-none').onclick = () => {
    state.checked.clear();
    list();
  };
  byId('mode').onchange = () => {
    settings.mode = byId('mode').value;
    if (state.current) state.current.mode = settings.mode;
    savedPreferences('');
    list();
    updatePreview();
  };
  for (const key of controls) byId(key).oninput = () => {
    updateOutputs();
    updatePreview();
  };
  byId('apply').onclick = () => applyAdjustments(false);
  byId('reset').onclick = () => applyAdjustments(true);
  byId('save-folder').onclick = () => startExport(true);
  // The launcher saves in a new folder next to the originals. The first save asks for their folder.
  launcherOutput.then((launcher) => {
    if (!launcher) return;
    byId('output-note').hidden = false;
    if (launcher.fixed) byId('output-note').textContent = 'Save to folder puts the corrected photos in ' + launcher.fixed + '.';
  });
  byId('save-zip').onclick = () => startExport(false);
  byId('format').onchange = () => {
    settings.format = byId('format').value;
    savedPreferences('');
  };
  byId('size').onchange = () => {
    settings.size = byId('size').value;
    savedPreferences('');
  };
  byId('save-preset').onclick = () => {
    const name = byId('preset-name').value.trim();
    if (!name) {
      byId('preset-status').textContent = 'Enter a preset name.';
      return;
    }
    const index = settings.presets.findIndex((preset) => preset.name === name);
    if (index === -1 && settings.presets.length >= 50) {
      byId('preset-status').textContent = 'Delete a preset before adding another.';
      return;
    }
    const preset = { name, mode: byId('mode').value, settings: readManual() };
    if (index >= 0) settings.presets[index] = preset;
    else settings.presets.push(preset);
    refreshPresets();
    byId('presets').value = name;
    savedPreferences('Preset saved.');
  };
  byId('load-preset').onclick = () => {
    const preset = settings.presets.find((entry) => entry.name === byId('presets').value);
    if (!preset) return;
    byId('mode').value = preset.mode;
    showManual(preset.settings);
    applyAdjustments(false);
  };
  byId('delete-preset').onclick = () => {
    settings.presets = settings.presets.filter((preset) => preset.name !== byId('presets').value);
    refreshPresets();
    savedPreferences('Preset deleted.');
  };
  window.addEventListener('beforeunload', (event) => {
    if (state.busy || canLoseWork()) event.preventDefault();
  });
  window.addEventListener('pagehide', (event) => {
    if (event.persisted) return;
    for (const url of urls) URL.revokeObjectURL(url);
    urls.clear();
    workerURLs.clear();
  });
  byId('mode').value = settings.mode;
  byId('format').value = settings.format;
  byId('size').value = settings.size;
  if (!prefs.available) byId('preset-status').textContent = 'Preferences are available for this session only.';
  refreshPresets();
  updateOutputs();
  if (jobId) void openJob();
})();
