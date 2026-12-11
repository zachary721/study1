// Shader kernels adapted from the user-supplied React Bits SlicedWaves.
const BAR_VERTEX = `#version 300 es
in vec2 aCorner;
in vec4 aShape;
in vec4 aTop;
in vec4 aBottom;
uniform vec2 uView;
uniform float uAngle;
out vec2 vLocal;
out vec4 vShape;
out vec4 vTop;
out vec4 vBottom;
void main() {
  float halo = aShape.z + 5.0;
  float reachX = aShape.z + max(aTop.w * 2.5, halo * 2.0);
  float reachY = aShape.w + max(aTop.w * 2.5, halo * 2.0);
  vec2 local = aCorner * vec2(reachX, reachY);
  vLocal = local;
  vShape = aShape;
  vTop = aTop;
  vBottom = aBottom;
  float c = cos(uAngle);
  float s = sin(uAngle);
  vec2 p = aShape.xy + local - uView * 0.5;
  p = vec2(c * p.x - s * p.y, s * p.x + c * p.y) + uView * 0.5;
  gl_Position = vec4(p.x / uView.x * 2.0 - 1.0, 1.0 - p.y / uView.y * 2.0, 0.0, 1.0);
}`;

const BAR_FRAGMENT = `#version 300 es
precision highp float;
in vec2 vLocal;
in vec4 vShape;
in vec4 vTop;
in vec4 vBottom;
uniform float uGlow;
uniform float uSlices;
uniform float uBase;
uniform float uHalfBar;
uniform float uScale;
out vec4 outColor;

float erfApprox(float x) {
  float a = x * x;
  float t = 1.0 - exp(-a * (1.2732395 + 0.147 * a) / (1.0 + 0.147 * a));
  return sign(x) * sqrt(max(t, 0.0));
}

float box(float d, float h, float s) {
  float k = 0.70710678 / max(s, 0.3);
  return 0.5 * (erfApprox((h - d) * k) + erfApprox((h + d) * k));
}

void main() {
  float blur = vTop.w;
  float body = box(vLocal.x, vShape.z, blur) * box(vLocal.y, vShape.w, blur * 1.15);
  float halo = vShape.z + 5.0;
  float glow = box(vLocal.x, vShape.z, halo) * box(vLocal.y, vShape.w, halo);
  float t = clamp(vLocal.y / max(vShape.w, 0.001) * 0.5 + 0.5, 0.0, 1.0);
  vec3 color = mix(vTop.rgb, vBottom.rgb, t);
  float v = clamp(vLocal.y / max(vShape.w, 0.001), -1.0, 1.0);
  float core = exp(-pow(vLocal.x / max(vShape.z + blur * 0.5, 0.5), 2.0) * 1.5);
  body *= (1.0 + 0.35 * core) * (1.0 - 0.35 * v * v * v * v);
  if (uSlices > 0.0) {
    float cell = vShape.z / max(uHalfBar, 0.00001) / uSlices;
    float y = (uBase - vShape.y - vLocal.y) / max(cell, 0.001);
    float f = 1.0 - abs(fract(y) - 0.5) * 2.0;
    float soft = clamp(blur / max(cell, 0.001) * 1.6, 0.04, 1.0);
    body *= smoothstep(0.28 - soft, 0.28 + soft, f);
  }
  vec3 tint = color * color / max(max(color.r, max(color.g, color.b)), 0.05);
  outColor = vec4((color * body + tint * uGlow * glow * 0.16) * vBottom.w * uScale, 1.0);
}`;

const QUAD_VERTEX = `#version 300 es
in vec2 aCorner;
void main() {
  gl_Position = vec4(aCorner, 0.0, 1.0);
}`;

const COMPOSITE = `#version 300 es
precision highp float;
uniform sampler2D uLight;
uniform vec2 uResolution;
uniform float uScale;
uniform float uExposure;
uniform float uGrain;
uniform float uTime;
uniform float uFade;
uniform float uOpacity;
uniform float uLightMode;
out vec4 outColor;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

float smootherstep(float edge, float x) {
  float t = clamp(x / max(edge, 0.0001), 0.0, 1.0);
  return t * t * t * (t * (t * 6.0 - 15.0) + 10.0);
}

void main() {
  vec3 hdr = texelFetch(uLight, ivec2(gl_FragCoord.xy), 0).rgb / uScale * uExposure;
  vec2 uv = gl_FragCoord.xy / uResolution;
  float edge = uFade * 0.5;
  float mask = smootherstep(edge, uv.x) * smootherstep(edge, 1.0 - uv.x) * smootherstep(edge, uv.y) * smootherstep(edge, 1.0 - uv.y);
  mask *= uOpacity;
  float grain = (hash(gl_FragCoord.xy + fract(uTime * 7.31) * 113.0) - 0.5) * uGrain;
  float peak = max(hdr.r, max(hdr.g, hdr.b));
  if (uLightMode > 0.5) {
    vec3 hue = hdr / max(peak, 0.0001);
    float tone = dot(hue, vec3(0.2126, 0.7152, 0.0722));
    vec3 color = pow(clamp(hue * min(1.0, 0.66 / max(tone, 0.001)), 0.0, 1.0), vec3(1.0 / 2.2));
    float alpha = clamp((1.0 - exp(-peak * 1.1)) * 0.85 * (1.0 + grain), 0.0, 1.0) * mask;
    outColor = vec4(color * alpha, alpha);
  } else {
    vec3 mapped = 1.0 - exp(-hdr);
    mapped = mix(mapped, vec3(1.0), smoothstep(1.1, 3.2, peak) * 0.75);
    float level = max(mapped.r, max(mapped.g, mapped.b));
    mapped = clamp(mapped + grain * (0.25 + level), 0.0, 1.0) * mask;
    outColor = vec4(mapped, max(mapped.r, max(mapped.g, mapped.b)));
  }
}`;

const TAU = Math.PI * 2;
const FOCAL = 1.1;
const DISTANCE = 2.6;
const ROTATION = -7 * Math.PI / 180;
const FRAME_INTERVAL = 1000 / 30;
const MAX_RENDER_SIZE = 960;
const RIBBONS = 3;
const PALETTE = [[241,190,101],[52,102,185],[113,153,222]]
  .map(color => color.map(channel => (channel / 255) ** 2.2));

function programFor(gl, vert, frag, attributes) {
  function compile(type, source) {
    const shader = gl.createShader(type);
    if (!shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader;
    gl.deleteShader(shader);
    return null;
  }
  const vertex = compile(gl.VERTEX_SHADER, vert);
  const fragment = compile(gl.FRAGMENT_SHADER, frag);
  const program = vertex && fragment ? gl.createProgram() : null;
  if (program) {
    gl.attachShader(program, vertex);
    gl.attachShader(program, fragment);
    attributes.forEach((name, index) => gl.bindAttribLocation(program, index, name));
    gl.linkProgram(program);
  }
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (program && gl.getProgramParameter(program, gl.LINK_STATUS)) return program;
  gl.deleteProgram(program);
  return null;
}

function uniforms(gl, program, names) {
  return Object.fromEntries(names.map(name => [name,gl.getUniformLocation(program,name)]));
}

function writeColor(instances, offset, tone) {
  const position = ((tone % PALETTE.length) + PALETTE.length) % PALETTE.length;
  const index = Math.floor(position);
  const next = PALETTE[(index + 1) % PALETTE.length];
  const amount = position - index;
  const mix = amount * amount * (3 - 2 * amount);
  PALETTE[index].forEach((channel, i) => {
    instances[offset + i] = channel + (next[i] - channel) * mix;
  });
}

function createRenderer(canvas) {
  const gl = canvas.getContext('webgl2', {
    alpha:true,premultipliedAlpha:true,antialias:false,depth:false,stencil:false,
    powerPreference:'low-power'
  });
  if (!gl) return null;

  const bars = programFor(gl, BAR_VERTEX, BAR_FRAGMENT, ['aCorner','aShape','aTop','aBottom']);
  const composite = programFor(gl, QUAD_VERTEX, COMPOSITE, ['aCorner']);
  if (!bars || !composite) {
    gl.deleteProgram(bars);
    gl.deleteProgram(composite);
    return null;
  }
  const barUniforms = uniforms(gl,bars,['uView','uAngle','uGlow','uSlices','uBase','uHalfBar','uScale']);
  const quadUniforms = uniforms(gl,composite,
    ['uLight','uResolution','uScale','uExposure','uGrain','uTime','uFade','uOpacity','uLightMode']);

  const barVao = gl.createVertexArray();
  const quadVao = gl.createVertexArray();
  const cornerBuffer = gl.createBuffer();
  const quadBuffer = gl.createBuffer();
  const instanceBuffer = gl.createBuffer();
  const lightTexture = gl.createTexture();
  const framebuffer = gl.createFramebuffer();
  const canFloat = Boolean(gl.getExtension('EXT_color_buffer_float'));
  let viewWidth = 0;
  let viewHeight = 0;
  let columns = [];
  let instances;
  let halfBar;
  let centerScale;
  let lightScale = canFloat ? 1 : .25;

  function dispose() {
    gl.deleteFramebuffer(framebuffer);
    gl.deleteTexture(lightTexture);
    [cornerBuffer,quadBuffer,instanceBuffer].forEach(buffer => gl.deleteBuffer(buffer));
    [barVao,quadVao].forEach(vao => gl.deleteVertexArray(vao));
    [bars,composite].forEach(program => gl.deleteProgram(program));
  }
  if (![barVao,quadVao,cornerBuffer,quadBuffer,instanceBuffer,lightTexture,framebuffer].every(Boolean)) {
    dispose();
    return null;
  }
  function writeCorners(vao, buffer, vertices) {
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
    gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(vertices),gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);
  }

  writeCorners(barVao,cornerBuffer,[-1,-1,1,-1,-1,1,1,1]);
  gl.bindBuffer(gl.ARRAY_BUFFER,instanceBuffer);
  for (let attribute = 1; attribute <= 3; attribute++) {
    gl.enableVertexAttribArray(attribute);
    gl.vertexAttribPointer(attribute,4,gl.FLOAT,false,48,(attribute - 1) * 16);
    gl.vertexAttribDivisor(attribute,1);
  }
  writeCorners(quadVao,quadBuffer,[-1,-1,3,-1,-1,3]);
  gl.bindVertexArray(null);

  gl.bindTexture(gl.TEXTURE_2D,lightTexture);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);

  function resize(width, height, ratio) {
    viewWidth = width;
    viewHeight = height;
    canvas.width = Math.max(1,Math.round(width * ratio));
    canvas.height = Math.max(1,Math.round(height * ratio));
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D,lightTexture);
    gl.bindFramebuffer(gl.FRAMEBUFFER,framebuffer);
    const allocateLight = useFloat => gl.texImage2D(gl.TEXTURE_2D,0,useFloat ? gl.RGBA16F : gl.RGBA,
      canvas.width,canvas.height,0,gl.RGBA,useFloat ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE,null);
    allocateLight(lightScale === 1);
    gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,lightTexture,0);
    if (lightScale === 1 && gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      lightScale = .25;
      allocateLight(false);
    }
    const ready = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);

    const focalLength = height * FOCAL;
    centerScale = focalLength / DISTANCE;
    const spacing = Math.min(30,Math.max(18,width / 54));
    const pitch = spacing / centerScale;
    halfBar = pitch * .265;
    const yaw = .32 * .66;
    const span = (Math.abs(Math.cos(ROTATION)) * width + Math.abs(Math.sin(ROTATION)) * height) / 2;
    const reach = Math.ceil(Math.max(width,height) * 2.4 / spacing);
    columns = [];
    for (let i = -reach; i <= reach; i++) {
      const x = i * pitch;
      const bend = .29 * Math.sin(x * .9 + .8);
      const depth = x * Math.sin(yaw) + bend * Math.cos(yaw) + DISTANCE;
      if (depth < .45) continue;
      const scale = focalLength / depth;
      const screenX = width / 2 + (x * Math.cos(yaw) - bend * Math.sin(yaw)) * scale;
      if (Math.abs(screenX - width / 2) > span + halfBar * scale + 60) continue;
      columns.push({x,screenX,depth,scale});
    }
    instances = new Float32Array(columns.length * RIBBONS * 12);
    return ready;
  }

  function paint(time) {
    const base = viewHeight * .70;
    const unit = viewHeight / centerScale;
    let count = 0;

    for (const {x,screenX,depth,scale} of columns) {
      for (let ribbon = 0; ribbon < RIBBONS; ribbon++) {
        const wave = .62 * Math.sin(TAU * .22 * x - time * 1.6 + ribbon * 2.1)
          + .38 * Math.sin(TAU * .42 * x + time * 2.25 + ribbon * 1.3);
        const swell = .5 + .5 * Math.sin(TAU * .154 * x + time * 1.1 + ribbon * 2.7);
        const tone = ribbon * 1.15 + x * .3 + time * .12;
        const index = count * 12;
        instances[index] = screenX;
        instances[index+1] = base - ((ribbon - 1) * .1 + wave * .135) * unit * scale;
        instances[index+2] = halfBar * scale;
        instances[index+3] = .095 * (.6 + .4 * swell) * unit * scale;
        writeColor(instances,index+4,tone-.22);
        instances[index+7] = .55 + 4.4 * Math.abs(DISTANCE/depth-1);
        writeColor(instances,index+8,tone+.22);
        instances[index+11] = .9;
        count++;
      }
    }
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.clearColor(0,0,0,0);
    gl.bindFramebuffer(gl.FRAMEBUFFER,framebuffer);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE,gl.ONE);
    gl.useProgram(bars);
    gl.uniform2f(barUniforms.uView,viewWidth,viewHeight);
    gl.uniform1f(barUniforms.uAngle,ROTATION);
    gl.uniform1f(barUniforms.uGlow,.42);
    gl.uniform1f(barUniforms.uSlices,0);
    gl.uniform1f(barUniforms.uBase,base);
    gl.uniform1f(barUniforms.uHalfBar,halfBar);
    gl.uniform1f(barUniforms.uScale,lightScale);
    gl.bindVertexArray(barVao);
    gl.bindBuffer(gl.ARRAY_BUFFER,instanceBuffer);
    gl.bufferData(gl.ARRAY_BUFFER,instances,gl.DYNAMIC_DRAW);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP,0,4,count);
    gl.disable(gl.BLEND);

    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(composite);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D,lightTexture);
    gl.uniform1i(quadUniforms.uLight,0);
    gl.uniform2f(quadUniforms.uResolution,canvas.width,canvas.height);
    gl.uniform1f(quadUniforms.uScale,lightScale);
    gl.uniform1f(quadUniforms.uExposure,1.68);
    gl.uniform1f(quadUniforms.uGrain,.025);
    gl.uniform1f(quadUniforms.uTime,time);
    gl.uniform1f(quadUniforms.uFade,.31);
    gl.uniform1f(quadUniforms.uOpacity,.73);
    gl.uniform1f(quadUniforms.uLightMode,1);
    gl.bindVertexArray(quadVao);
    gl.drawArrays(gl.TRIANGLES,0,3);
    gl.bindVertexArray(null);
  }
  return {resize,paint,dispose};
}

export function mountSlicedWaves(root) {
  const noop = () => {};
  if (!root || !window.IntersectionObserver || !window.ResizeObserver) return noop;
  const canvas = document.createElement('canvas');
  canvas.className = 'sliced-waves-canvas';
  canvas.setAttribute('aria-hidden','true');
  root.append(canvas);
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const events = new AbortController();
  let visible = false;
  let disposed = false;
  let failed = false;
  let contextLost = false;
  let renderer;
  let frame = 0;
  let last = null;
  let time = .45;
  let needsResize = true;

  function stop() {
    cancelAnimationFrame(frame);
    frame = 0;
    last = null;
  }
  function usable() {
    return visible && !disposed && !motion.matches && !document.hidden && !failed && !contextLost;
  }
  function fail() {
    failed = true;
    renderer?.dispose();
    renderer = null;
    root.classList.remove('waves-ready');
    stop();
  }
  function tick(timestamp) {
    frame = 0;
    if (!usable()) return;
    if (needsResize || last === null || timestamp - last >= FRAME_INTERVAL - 1) {
      try {
        renderer ??= createRenderer(canvas);
        if (!renderer) return fail();
        if (needsResize) {
          const width = root.clientWidth;
          const height = root.clientHeight;
          if (!width || !height) return;
          const ratio = Math.min(window.devicePixelRatio || 1,1.2,MAX_RENDER_SIZE / Math.max(width,height));
          if (!renderer.resize(width,height,ratio)) return fail();
          needsResize = false;
        }
        if (last !== null) time += Math.min(.05,(timestamp-last)/1000) * .32;
        last = timestamp;
        renderer.paint(time);
        root.classList.add('waves-ready');
      } catch {
        return fail();
      }
    }
    frame = requestAnimationFrame(tick);
  }
  function wake() {
    if (usable() && !frame) frame = requestAnimationFrame(tick);
    else if (!usable()) stop();
  }
  const intersection = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    wake();
  });
  intersection.observe(root);
  const resize = new ResizeObserver(() => {
    needsResize = true;
    wake();
  });
  resize.observe(root);
  const listener = {signal:events.signal};
  document.addEventListener('visibilitychange',wake,listener);
  motion.addEventListener('change',() => {
    if (motion.matches) root.classList.remove('waves-ready');
    wake();
  },listener);
  canvas.addEventListener('webglcontextlost',event => {
    event.preventDefault();
    contextLost = true;
    renderer = null;
    root.classList.remove('waves-ready');
    stop();
  },listener);
  canvas.addEventListener('webglcontextrestored',() => {
    contextLost = false;
    needsResize = true;
    wake();
  },listener);
  return () => {
    disposed = true;
    stop();
    events.abort();
    resize.disconnect();
    intersection.disconnect();
    renderer?.dispose();
    canvas.remove();
    root.classList.remove('waves-ready');
  };
}


