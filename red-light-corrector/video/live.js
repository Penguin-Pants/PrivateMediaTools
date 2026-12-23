'use strict';

// Draws a video on a canvas with the correction, so that a change shows immediately. The page needs no new preview file.
globalThis.RlcLive = (() => {
  const vertex = 'attribute vec2 corner; varying vec2 at; void main() { at = vec2(corner.x, 1.0 - corner.y); gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0); }';
  // The same steps as filterGraph in transcode.mjs: the colorbalance filter of FFmpeg with pl=1, and then the saturation.
  // automatic.mjs has them in JavaScript. tests/video.cjs compares this picture with an exported video.
  const fragment = `
    precision highp float;
    varying vec2 at;
    uniform sampler2D frame;
    uniform vec3 balance;
    uniform float saturation;
    uniform float split;
    uniform float width;
    float hue(float n, float h, float s, float l) {
      float k = mod(n + h / 30.0, 12.0);
      return clamp(l - s * min(l, 1.0 - l) * max(min(min(k - 3.0, 9.0 - k), 1.0), -1.0), 0.0, 1.0);
    }
    vec3 balanced(vec3 source) {
      float sum = max(source.r, max(source.g, source.b)) + min(source.r, min(source.g, source.b));
      float shadows = clamp((0.333 - sum) * 4.0 + 0.5, 0.0, 1.0) * 0.7;
      float middle = clamp((sum - 0.333) * 4.0 + 0.5, 0.0, 1.0) * clamp((0.667 - sum) * 4.0 + 0.5, 0.0, 1.0) * 0.7;
      float lights = clamp((sum - 0.667) * 4.0 + 0.5, 0.0, 1.0) * 0.7;
      vec3 color = clamp(source + balance * (shadows * 0.55 + middle + lights * 0.7), 0.0, 1.0);
      float high = max(color.r, max(color.g, color.b));
      float low = min(color.r, min(color.g, color.b));
      float range = high - low;
      float l = sum / 2.0;
      if (range <= 0.0 || high >= 1.0 || low <= 0.0) return vec3(l);
      float h = 60.0 * (high == color.r ? (color.g - color.b) / range
        : high == color.g ? 2.0 + (color.b - color.r) / range : 4.0 + (color.r - color.g) / range);
      if (h < 0.0) h += 360.0;
      float s = range / (1.0 - abs(2.0 * l - 1.0));
      return vec3(hue(0.0, h, s, l), hue(8.0, h, s, l), hue(4.0, h, s, l));
    }
    void main() {
      vec3 color = texture2D(frame, at).rgb;
      if (at.x >= split) {
        if (balance != vec3(0.0)) color = balanced(color);
        color = clamp(mix(vec3(dot(color, vec3(0.2126, 0.7152, 0.0722))), color, saturation), 0.0, 1.0);
      }
      float line = abs(at.x - split) * width;
      if (split > 0.0 && split < 1.0 && line < 3.0) color = vec3(line < 1.5 ? 1.0 : 0.0);
      gl_FragColor = vec4(color, 1.0);
    }`;

  function start(canvas) {
    const gl = canvas.getContext('webgl', { alpha: false, preserveDrawingBuffer: true });
    if (!gl) return null;
    let places;

    function prepare() {
      const program = gl.createProgram();
      for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
        const shader = gl.createShader(type);
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        gl.attachShader(program, shader);
      }
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return false;
      gl.useProgram(program);
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
      const corner = gl.getAttribLocation(program, 'corner');
      gl.enableVertexAttribArray(corner);
      gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
      gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
      for (const name of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, name, gl.CLAMP_TO_EDGE);
      for (const name of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, name, gl.LINEAR);
      places = Object.fromEntries(['balance', 'saturation', 'split', 'width'].map((name) => [name, gl.getUniformLocation(program, name)]));
      return true;
    }

    if (!prepare()) return null;
    canvas.addEventListener('webglcontextlost', (event) => event.preventDefault());
    canvas.addEventListener('webglcontextrestored', prepare);

    // Left of `split` (0 to 1) is the original picture. 0 shows only the correction and 1 shows only the original.
    return (video, { red, green, blue, saturation }, split) => {
      if (video.readyState < 2 || gl.isContextLost()) return;
      if (canvas.width !== video.videoWidth || canvas.height !== video.videoHeight) {
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
      }
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, video);
      gl.uniform3f(places.balance, red, green, blue);
      gl.uniform1f(places.saturation, saturation);
      gl.uniform1f(places.split, split >= 1 ? 2 : split);
      gl.uniform1f(places.width, canvas.width);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    };
  }

  return { start };
})();
