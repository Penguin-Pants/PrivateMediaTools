'use strict';

globalThis.RlcZip = (() => {
  const encoder = new TextEncoder();
  const limit = 256 * 1024 * 1024;

  function filename(original, mode, type, used) {
    let stem = original.replace(/\.[^.]+$/, '').normalize('NFC')
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').replace(/[ .]+$/, '').slice(0, 110).toWellFormed().trim();
    if (!stem) stem = 'photo';
    if (/^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/i.test(stem)) stem = '_' + stem;
    const suffix = '_' + mode.toLowerCase();
    const extension = type === 'image/png' ? '.png' : '.jpg';
    let name = stem + suffix + extension;
    let number = 2;
    while (used.has(name.toLowerCase())) {
      name = stem + suffix + '_' + number + extension;
      number += 1;
    }
    used.add(name.toLowerCase());
    return name;
  }

  // The basic ZIP date is local time in steps of 2 seconds. The extra field holds UTC seconds.
  function dates(modified) {
    const date = new Date(modified);
    const year = date.getFullYear();
    if (modified === undefined || !(year >= 1980 && year < 2038)) return { time: 0, day: 33, extra: new Uint8Array() };
    const extra = new Uint8Array(9);
    const view = new DataView(extra.buffer);
    view.setUint16(0, 0x5455, true);
    view.setUint16(2, 5, true);
    view.setUint8(4, 1);
    view.setInt32(5, Math.floor(modified / 1000), true);
    return {
      time: date.getHours() * 2048 + date.getMinutes() * 32 + (date.getSeconds() >> 1),
      day: (year - 1980) * 512 + (date.getMonth() + 1) * 32 + date.getDate(),
      extra,
    };
  }

  async function checksum(blob) {
    let checksum = 0;
    const reader = blob.stream().getReader();
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) return checksum;
        checksum = RlcMetadata.crc32(value, checksum);
      }
    } finally {
      reader.releaseLock();
    }
  }

  class Volume {
    constructor() {
      this.local = [];
      this.central = [];
      this.offset = 0;
      this.directoryBytes = 0;
    }

    fits(name, blob) {
      return this.offset + this.directoryBytes + blob.size + 116 + 2 * encoder.encode(name).length <= limit;
    }

    // `modified` is a time in ms. Without it, the entry has the fixed date 1980-01-01.
    async add(name, blob, modified) {
      if (!this.fits(name, blob)) throw new Error('This image exceeds the 256 MiB ZIP volume limit.');
      const file = encoder.encode(name);
      const crc = await checksum(blob);
      const { time, day, extra } = dates(modified);
      const header = new Uint8Array(30 + file.length + extra.length);
      const local = new DataView(header.buffer);
      local.setUint32(0, 0x04034b50, true);
      local.setUint16(4, 20, true);
      local.setUint16(6, 0x0800, true);
      local.setUint16(10, time, true);
      local.setUint16(12, day, true);
      local.setUint32(14, crc, true);
      local.setUint32(18, blob.size, true);
      local.setUint32(22, blob.size, true);
      local.setUint16(26, file.length, true);
      local.setUint16(28, extra.length, true);
      header.set(file, 30);
      header.set(extra, 30 + file.length);
      const entry = new Uint8Array(46 + file.length + extra.length);
      const directory = new DataView(entry.buffer);
      directory.setUint32(0, 0x02014b50, true);
      directory.setUint16(4, 20, true);
      entry.set(header.subarray(4, 30), 6);
      directory.setUint32(42, this.offset, true);
      entry.set(file, 46);
      entry.set(extra, 46 + file.length);
      this.central.push(entry);
      this.local.push(header, blob);
      this.offset += header.length + blob.size;
      this.directoryBytes += entry.length;
    }

    finish() {
      const end = new Uint8Array(22);
      const view = new DataView(end.buffer);
      view.setUint32(0, 0x06054b50, true);
      view.setUint16(8, this.central.length, true);
      view.setUint16(10, this.central.length, true);
      view.setUint32(12, this.directoryBytes, true);
      view.setUint32(16, this.offset, true);
      return new Blob([...this.local, ...this.central, end], { type: 'application/zip' });
    }
  }

  return { filename, Volume };
})();
