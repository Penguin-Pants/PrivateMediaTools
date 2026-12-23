// Edge repair: the user paints on the cutout to bring parts back or to remove parts.
// The mask is a canvas with the size of the photo. Only its alpha is important. The brush strokes are kept as lists of
// points. Undo clears the area of the last stroke and paints the other strokes there again, so it needs little memory.

const $ = (id) => document.getElementById(id);
const main = document.querySelector("main");
const [stage, sheet, ghost, ring, tools, sizeInput, zoomInput, undoBtn, fixBtn] =
  ["stage", "sheet", "ghost", "ring", "tools", "size", "zoom", "undo", "fix"].map($);
const brushes = { back: $("bring-back"), remove: $("remove") };

const HARD_CENTER = 0.5; // The part of the brush that is not soft.
const STEP = 0.1; // The distance between two dabs, as a part of the brush size.

function newCanvas(width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

function makeDab(size) {
  const dab = newCanvas(Math.ceil(size), Math.ceil(size));
  const ctx = dab.getContext("2d");
  const r = size / 2;
  const soft = ctx.createRadialGradient(r, r, r * HARD_CENTER, r, r, r);
  soft.addColorStop(0, "rgb(255 255 255 / 1)");
  soft.addColorStop(1, "rgb(255 255 255 / 0)");
  ctx.fillStyle = soft;
  ctx.fillRect(0, 0, dab.width, dab.height);
  return dab;
}

export class Repair {
  // canvas: shows the cutout. onChange: called after each stroke and each undo.
  constructor(canvas, onChange) {
    this.canvas = canvas;
    this.onChange = onChange;
    this.brush = "back";
    this.close();

    for (const [name, button] of Object.entries(brushes)) button.addEventListener("click", () => this.choose(name));
    undoBtn.addEventListener("click", () => this.undo());
    zoomInput.addEventListener("input", () => this.layout());
    sizeInput.addEventListener("input", () => this.moveRing());
    addEventListener("resize", () => this.layout());
    addEventListener("keydown", (e) => {
      if (this.active && (e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z") {
        e.preventDefault();
        this.undo();
      }
    });
    stage.addEventListener("wheel", (e) => {
      if (!this.active || !e.ctrlKey) return;
      e.preventDefault(); // Ctrl and the wheel enlarge the photo, not the page.
      zoomInput.value = Number(zoomInput.value) * (e.deltaY < 0 ? 1.25 : 0.8);
      this.layout(e);
    }, { passive: false });

    canvas.addEventListener("pointerdown", (e) => {
      if (!this.active || this.busy || e.button !== 0 || this.stroke) return;
      canvas.setPointerCapture(e.pointerId);
      this.moveRing(e);
      this.begin(this.point(e));
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!this.active) return;
      this.moveRing(e);
      if (this.stroke) this.extend((e.getCoalescedEvents?.() ?? [e]).map((move) => this.point(move)));
    });
    for (const type of ["pointerup", "pointercancel"]) canvas.addEventListener(type, () => this.end());
    canvas.addEventListener("pointerleave", () => { if (!this.stroke) ring.hidden = true; });
  }

  get changed() {
    return this.strokes.length > 0;
  }

  // Forgets the photo and its strokes.
  close() {
    this.show(false);
    this.cutout?.close();
    this.photo?.close();
    this.cutout = this.photo = this.maskCanvas = this.stroke = this.finished = null;
    ghost.width = ghost.height = 0;
    this.strokes = [];
    this.loaded = false;
    undoBtn.disabled = true;
  }

  async open(cutout, photo) {
    [this.cutout, this.photo] = await Promise.all([createImageBitmap(cutout), createImageBitmap(photo)]);
    const { width, height } = this.cutout;
    this.maskCanvas = newCanvas(width, height);
    this.resetMask(0, 0, width, height);
    ghost.width = width;
    ghost.height = height;
    ghost.getContext("2d").drawImage(this.photo, 0, 0);
    this.loaded = true;
  }

  show(active) {
    this.active = active;
    main.classList.toggle("repair", active);
    tools.hidden = !active;
    ring.hidden = true;
    fixBtn.textContent = active ? "Done" : "Fix edges";
    zoomInput.value = 1;
    if (active) this.choose(this.brush);
    else {
      ghost.hidden = true;
      sheet.style.width = sheet.style.height = "";
    }
    this.layout();
  }

  setBusy(busy) {
    this.busy = busy;
    undoBtn.disabled = busy || !this.changed;
  }

  choose(brush) {
    this.brush = brush;
    for (const [name, button] of Object.entries(brushes)) button.setAttribute("aria-pressed", name === brush);
    ghost.hidden = brush !== "back";
  }

  // Sets the size of the photo on the screen. The point below the pointer, or the center, stays in place.
  layout(pointer) {
    if (!this.active) return;
    const box = stage.getBoundingClientRect();
    const [x, y] = pointer ? [pointer.clientX - box.left, pointer.clientY - box.top] : [box.width / 2, box.height / 2];
    const before = sheet.getBoundingClientRect();
    const [partX, partY] = [(box.left + x - before.left) / before.width, (box.top + y - before.top) / before.height];
    const { width, height } = this.canvas;
    const scale = Math.min((box.width - 2) / width, (box.height - 2) / height) * Number(zoomInput.value);
    sheet.style.width = `${width * scale}px`;
    sheet.style.height = `${height * scale}px`;
    const after = sheet.getBoundingClientRect();
    stage.scrollLeft += after.left + partX * after.width - box.left - x;
    stage.scrollTop += after.top + partY * after.height - box.top - y;
  }

  moveRing(e) {
    ring.style.width = ring.style.height = `${sizeInput.value}px`;
    if (!e) return;
    ring.style.left = `${e.clientX}px`;
    ring.style.top = `${e.clientY}px`;
    ring.hidden = false;
  }

  // The place of the pointer in pixels of the photo.
  point(e) {
    const box = this.canvas.getBoundingClientRect();
    return [(e.clientX - box.left) * (this.canvas.width / box.width), (e.clientY - box.top) * (this.canvas.height / box.height)];
  }

  begin(point) {
    // The brush has the same size on the screen at each zoom, so a larger zoom gives finer work.
    const size = Math.max(1, Number(sizeInput.value) * (this.canvas.width / this.canvas.getBoundingClientRect().width));
    this.stroke = { brush: this.brush, size, dab: makeDab(size), points: [point] };
    this.finished = null;
    this.strokes.push(this.stroke);
    this.paint(this.stroke, 0);
    this.onChange();
  }

  extend(targets) {
    const { points, size } = this.stroke;
    const first = points.length;
    const step = Math.max(0.5, size * STEP);
    for (const [x, y] of targets) {
      const [fromX, fromY] = points.at(-1);
      const distance = Math.hypot(x - fromX, y - fromY);
      for (let at = step; at <= distance; at += step) points.push([fromX + ((x - fromX) * at) / distance, fromY + ((y - fromY) * at) / distance]);
    }
    if (points.length > first) this.paint(this.stroke, first);
  }

  end() {
    if (!this.stroke) return;
    this.stroke = null;
    undoBtn.disabled = this.busy;
  }

  undo() {
    if (this.busy || this.stroke || !this.changed) return;
    const last = this.strokes.pop();
    const area = this.area(last, 0);
    this.finished = null;
    if (area) {
      this.resetMask(...area);
      for (const stroke of this.strokes) this.paintMask(stroke, 0, area);
      this.refresh(area);
    }
    undoBtn.disabled = !this.changed;
    this.onChange();
  }

  // The part of the photo that the points of a stroke touch, in full pixels. Returns null if it is outside the photo.
  area({ points, size }, first) {
    let [left, top, right, bottom] = [Infinity, Infinity, -Infinity, -Infinity];
    for (let i = first; i < points.length; i++) {
      const [x, y] = points[i];
      left = Math.min(left, x);
      top = Math.min(top, y);
      right = Math.max(right, x);
      bottom = Math.max(bottom, y);
    }
    const r = size / 2 + 2;
    left = Math.max(0, Math.floor(left - r));
    top = Math.max(0, Math.floor(top - r));
    const width = Math.min(this.canvas.width, Math.ceil(right + r)) - left;
    const height = Math.min(this.canvas.height, Math.ceil(bottom + r)) - top;
    return width > 0 && height > 0 ? [left, top, width, height] : null;
  }

  paint(stroke, first) {
    const area = this.area(stroke, first);
    if (!area) return;
    this.paintMask(stroke, first, area);
    this.refresh(area);
  }

  // Draws in one area of a canvas only.
  static within(canvas, area, draw) {
    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.beginPath();
    ctx.rect(...area);
    ctx.clip();
    draw(ctx);
    ctx.restore();
  }

  paintMask({ brush, size, dab, points }, first, area) {
    Repair.within(this.maskCanvas, area, (ctx) => {
      if (brush === "remove") ctx.globalCompositeOperation = "destination-out";
      const [left, top, width, height] = area;
      for (let i = first; i < points.length; i++) {
        const [x, y] = [points[i][0] - size / 2, points[i][1] - size / 2];
        if (x < left + width && y < top + height && x + dab.width > left && y + dab.height > top) ctx.drawImage(dab, x, y);
      }
    });
  }

  // Sets an area of the mask to the result of the model.
  resetMask(...area) {
    Repair.within(this.maskCanvas, area, (ctx) => {
      ctx.clearRect(...area);
      ctx.drawImage(this.cutout, ...area, ...area);
      ctx.globalCompositeOperation = "source-in";
      ctx.fillStyle = "#fff";
      ctx.fillRect(...area);
    });
  }

  refresh(area) {
    Repair.within(this.canvas, area, (ctx) => {
      ctx.clearRect(...area);
      ctx.drawImage(this.photo, ...area, ...area);
      ctx.globalCompositeOperation = "destination-in";
      ctx.drawImage(this.maskCanvas, ...area, ...area);
    });
  }

  mask() {
    return new Promise((resolve, reject) => {
      this.maskCanvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("not enough memory for the repair"))), "image/png");
    });
  }
}
