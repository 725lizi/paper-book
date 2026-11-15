/* 纸书智伴 M0 · 设备探针
 * 纯原生 JS，无任何依赖；所有测量都在本机完成，数据只写 logs/。
 * 无头浏览器里跑时（没有麦克风/触屏），各模块会降级并仍然完成初始化，
 * 这样 CI 可以用 data-probe-ready 判断页面是否正常渲染。
 *
 * 2026-11-11 起，页面第一项是「语音链路实测」：
 *   按住说话 → 松开记为话音结束（speech_end）→ ASR → /api/chat → TTS → 播放
 *   → 用 playback.first_audio_at_ms 减 speech_end 得到官方口径的 2 秒指标。
 */
(function () {
  "use strict";

  var state = {
    runId: "run-" + Math.random().toString(16).slice(2, 10),
    spans: [],
    env: {},
    results: {},
    mic: null,
    audio: null,
    calib: { results: [] },
    gesture: { maxPointers: 0 },
    fps: null,
    touch: null,
    chain: null,
    net: null,
    config: null,
    backend: "unknown",
    // 可选真实语音（Vosk + edge-tts）；关闭/缺依赖时走 mock
    realVoice: { enabled: false, available: false, reasons: [] },
    llm: { key_present: false, primary_enabled: false, model: "" },
    voiceBuild: "",
    pendingFallback: null,
    // 官方式统计口径：一次测量会话开头的前 N 次只预热，不计入达标比例。
    warmup: { target: 2, done: 0 },
    singleMachine: null,
    // 已上报到服务端的 span 下标：每次只上报新增部分，避免重复点击导致重复入库
    reportedUpTo: 0,
    forceFault: false,
  };

  function $(id) {
    return document.getElementById(id);
  }

  function nowMs() {
    return performance.now();
  }

  function round(n, d) {
    if (n === null || n === undefined || Number.isNaN(n)) return "-";
    return Number(Number(n).toFixed(d === undefined ? 1 : d));
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function setStatus(id, text, kind) {
    var el = $(id);
    if (!el) return;
    el.textContent = text;
    el.className = "status" + (kind ? " " + kind : "");
  }

  function metricList(id, items) {
    var el = $(id);
    if (!el) return;
    el.innerHTML = items
      .map(function (it) {
        return "<li><span>" + esc(it[0]) + "</span><span class=\"v\">" + esc(it[1]) + "</span></li>";
      })
      .join("");
  }

  function record(label, value, note) {
    state.results[label] = { value: value, note: note || "", ts: new Date().toISOString() };
    renderResults();
  }

  function renderResults() {
    var body = $("results-table") && $("results-table").querySelector("tbody");
    if (!body) return;
    var keys = Object.keys(state.results);
    if (!keys.length) {
      body.innerHTML = "<tr><td colspan=\"3\">还没有数据，按上面 ①~⑦ 各做一次测试</td></tr>";
      return;
    }
    body.innerHTML = keys
      .map(function (k) {
        var r = state.results[k];
        return "<tr><td>" + esc(k) + "</td><td><b>" + esc(r.value) + "</b></td><td>" + esc(r.note) + "</td></tr>";
      })
      .join("");
  }

  function addSpan(name, tier, durMs, status, attrs, startMs, runId) {
    // start_ms 必须是相对该 run 起点的真实偏移；旧调用不传时保持 0（只作单环节统计，
    // 不参与 e2e_voice）。语音链路会显式传真实偏移，这是 2 秒口径能算准的前提。
    state.spans.push({
      v: 1,
      run_id: runId || state.runId,
      span_id: "sp-" + Math.random().toString(16).slice(2, 12),
      parent_id: null,
      name: name,
      tier: tier,
      start_ms: Math.max(0, round(startMs === undefined ? 0 : startMs)),
      dur_ms: Math.max(0, round(durMs, 2)),
      status: status || "ok",
      attempt: 1,
      ts_wall: new Date().toISOString(),
      attrs: attrs || {},
    });
  }

  function showBanner(text, kind) {
    var el = $("net-banner");
    if (!el) return;
    if (!text) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.hidden = false;
    el.textContent = text;
    el.className = "banner " + (kind || "warn");
  }

  /* 把浏览器错误翻译成用户能照做的中文原因，而不是甩一个英文异常名。 */
  function friendly(err) {
    var name = (err && err.name) || "";
    var map = {
      NotAllowedError: "浏览器或系统拒绝了麦克风权限：点地址栏左侧的图标 → 允许麦克风；再到系统隐私设置里打开“允许桌面应用访问麦克风”。",
      PermissionDeniedError: "麦克风权限被拒绝：请在浏览器设置与系统隐私设置中允许本页使用麦克风。",
      NotFoundError: "没有找到麦克风：检查设备是否插好、是否被禁用。",
      DevicesNotFoundError: "没有找到麦克风：检查设备是否插好、是否被禁用。",
      NotReadableError: "麦克风被其它程序占用：关掉会议/录音软件后重试。",
      TrackStartError: "麦克风无法启动：可能被其它程序占用，关掉后重试。",
      OverconstrainedError: "当前麦克风不支持请求的参数：换一个输入设备再试。",
      SecurityError: "当前不是安全上下文：请用本机回环地址（127.0.0.1 / localhost）打开，不要用 file:// 或局域网 IP。",
      AbortError: "麦克风启动被中断：重试一次。",
    };
    if (map[name]) return map[name];
    if (!window.isSecureContext) {
      return "当前不是安全上下文（需要 127.0.0.1 / localhost / https），浏览器会禁用麦克风。请改用 " +
        (window.location.origin || "本机回环地址") + " 打开。";
    }
    return (err && err.message) || String(err);
  }

  /* ---------------- 环境 ---------------- */
  function initEnv() {
    state.env = {
      ua: navigator.userAgent,
      platform: navigator.platform || "",
      screen: screen.width + "×" + screen.height,
      viewport: window.innerWidth + "×" + window.innerHeight,
      dpr: window.devicePixelRatio || 1,
      maxTouchPoints: navigator.maxTouchPoints || 0,
      secureContext: !!window.isSecureContext,
      online: navigator.onLine,
      language: navigator.language,
      cores: navigator.hardwareConcurrency || 0,
      audioContext: !!(window.AudioContext || window.webkitAudioContext),
      mediaDevices: !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia),
      pointerEvents: !!window.PointerEvent,
      time: new Date().toISOString(),
    };
    var chips = $("env-chips");
    if (!chips) return;
    var list = [
      ["屏幕", state.env.screen],
      ["视口", state.env.viewport],
      ["DPR", state.env.dpr],
      ["触控点", state.env.maxTouchPoints],
      ["安全上下文", state.env.secureContext ? "是" : "否"],
      ["麦克风 API", state.env.mediaDevices ? "可用" : "不可用"],
      ["Pointer 事件", state.env.pointerEvents ? "支持" : "不支持"],
      ["语言", state.env.language],
      ["在线", state.env.online ? "是" : "否"],
    ];
    chips.innerHTML = list
      .map(function (it) {
        return '<span class="chip"><b>' + esc(it[0]) + '</b> ' + esc(it[1]) + "</span>";
      })
      .join("");
    var note = $("env-note");
    if (note && !state.env.mediaDevices) {
      note.textContent = "当前环境没有麦克风 API（无头浏览器或非 https/非 localhost），语音链路会跳过，其余项照常可测。";
    }
  }

  /* ---------------- 单机部署形态 ---------------- */
  // 官方 FAQ 2026-11-12：后端与网页演示在同一台设备。这里把"是否回环、
  // 页面与接口是否同源"显式显示出来，录屏/答辩时一眼能证明没有依赖第二台设备。
  function isLoopbackHost(host) {
    return host === "127.0.0.1" || host === "localhost" || host === "[::1]" || host === "::1";
  }

  function initSingleMachine() {
    var host = window.location.hostname;
    var loopback = isLoopbackHost(host);
    var origin = window.location.origin || host;
    state.singleMachine = {
      origin: origin,
      loopback: loopback,
      sameOrigin: true, // 页面与 /api/* 都是相对路径，浏览器强制同源
      secureContext: !!window.isSecureContext,
    };
    var el = $("single-status");
    if (el) {
      var chips = [
        ["运行形态", loopback ? "单机（后端与页面同源）" : "非单机回环"],
        ["页面地址", origin],
        ["页面/接口同源", "是"],
        ["麦克风安全上下文", window.isSecureContext ? "是" : "否"],
      ];
      el.innerHTML = chips
        .map(function (it) {
          return '<span class="chip"><b>' + esc(it[0]) + "</b> " + esc(it[1]) + "</span>";
        })
        .join("");
    }
    if (!loopback) {
      showBanner("当前不是本机回环地址，浏览器会禁用麦克风。官方演示请用 http://127.0.0.1:8765/ 打开。", "warn");
    }
  }

  /* ---------------- 配置 / 网络状态 ---------------- */
  async function initConfigAndStatus() {
    try {
      var cfgResp = await fetch("/api/config");
      state.config = await cfgResp.json();
      var warm = state.config && state.config.warmup ? state.config.warmup : {};
      var runs = Number(warm.runs);
      if (isFinite(runs) && runs >= 0) state.warmup.target = runs;
      state.realVoice = (state.config && state.config.real_voice) || { enabled: false, available: false, reasons: [] };
      state.llm = (state.config && state.config.llm) || { key_present: false, primary_enabled: false, model: "" };
      state.voiceBuild = (state.config && state.config.voice_build) || "旧服务";
      renderChainTarget();
      renderWarmupStatus();
      renderRealVoiceStatus();
    } catch (err) {
      showBanner("读取配置失败：" + friendly(err), "warn");
    }
    try {
      var stResp = await fetch("/api/status");
      state.net = await stResp.json();
      var providers = state.net.providers || [];
      state.backend = providers.some(function (p) { return p.enabled && p.kind !== "mock"; }) ? "real" : "mock";
      renderNetStatus();
      if (state.net.degraded) {
        showBanner("有模型线路处于熔断状态，当前会自动走备用或兜底内容。", "warn");
      }
    } catch (err) {
      // 状态接口失败不阻塞页面：埋点链路本身还能用
      showBanner("读取网络状态失败：" + friendly(err), "warn");
    }
  }

  function renderChainTarget() {
    var budget = state.config && state.config.budget ? state.config.budget : {};
    var official = budget.official || {};
    var target = official.e2e_voice;
    var warm = state.warmup.target;
    var backendText = useRealVoice() ? "真实语音" : "mock 语音";
    var el = $("chain-target");
    if (el) {
      el.textContent = target
        ? "官方目标 " + target + "ms（" + backendText + "；话音结束→TTS首音；前 " + warm + " 次预热不计入，按达标比例统计）"
        : "官方目标未配置";
    }
  }

  function renderWarmupStatus() {
    var el = $("chain-warmup");
    if (!el) return;
    var total = state.warmup.target;
    var done = state.warmup.done;
    if (!total) {
      el.textContent = "预热已关闭：每次测量都计入统计";
    } else if (done < total) {
      el.textContent = "预热 " + done + "/" + total + "：接下来 " + (total - done) + " 次不计入统计";
    } else {
      el.textContent = "预热完成（" + done + " 次）：后续测量计入达标比例";
    }
    el.className = "status " + (done < total ? "warn" : "ok");
  }

  function renderRealVoiceStatus() {
    var el = $("real-status");
    if (!el) return;
    var rv = state.realVoice || {};
    var chips = [
      ["语音后端", rv.enabled && rv.available ? "真实（Vosk + edge-tts）" : "mock"],
      ["真实语音开关", rv.enabled ? "开" : "关"],
      ["依赖状态", rv.available ? "就绪" : (rv.reasons && rv.reasons.length ? rv.reasons[0] : "未就绪")],
      ["LLM Key", state.llm && state.llm.key_present ? "已配置" : "未配置"],
      ["LLM 主服务", state.llm && state.llm.primary_enabled ? "已启用" : "未启用"],
      ["语音模块版本", state.voiceBuild || "-"],
    ];
    el.innerHTML = chips
      .map(function (it) {
        return '<span class="chip"><b>' + esc(it[0]) + "</b> " + esc(it[1]) + "</span>";
      })
      .join("");
  }

  function renderNetStatus() {
    var el = $("net-status");
    if (!el) return;
    var providers = (state.net && state.net.providers) || [];
    var breakers = (state.net && state.net.breakers) || [];
    var byName = {};
    breakers.forEach(function (b) { byName[b.provider] = b; });
    var chips = [
      ["当前后端", state.backend === "real" ? "真实服务" : "本地 mock"],
    ].concat(
      providers.map(function (p) {
        var b = byName[p.name] || {};
        return [p.name, (p.enabled ? "启用" : "关闭") + (b.state ? " / " + b.state : "")];
      })
    );
    el.innerHTML = chips
      .map(function (it) {
        return '<span class="chip"><b>' + esc(it[0]) + "</b> " + esc(it[1]) + "</span>";
      })
      .join("");
  }

  async function refreshMicDevices() {
    var sel = $("mic-device");
    if (!sel || !navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    try {
      var devices = await navigator.mediaDevices.enumerateDevices();
      var inputs = devices.filter(function (d) { return d.kind === "audioinput"; });
      var current = sel.value;
      sel.innerHTML = inputs
        .map(function (d, i) {
          var label = d.label || "麦克风 " + (i + 1) + "（授权后显示名称）";
          return '<option value="' + esc(d.deviceId) + '">' + esc(label) + "</option>";
        })
        .join("");
      if (current) sel.value = current;
    } catch (err) {
      /* 枚举失败不影响主流程 */
    }
  }

  /* ---------------- 音频上下文 ---------------- */
  var audioCtx = null;
  function ensureCtx() {
    if (!audioCtx) {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) throw new Error("浏览器不支持 Web Audio");
      audioCtx = new Ctx();
    }
    if (audioCtx.state === "suspended") audioCtx.resume();
    return audioCtx;
  }

  /* ---------------- ② 麦克风 ---------------- */
  async function startMic() {
    var btn = $("btn-mic");
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus("mic-status", "此环境不支持麦克风（无头浏览器/非安全上下文）", "warn");
      return;
    }
    if (!window.isSecureContext) {
      setStatus("mic-status", "当前不是安全上下文：请用 http://127.0.0.1:8765/ 或本机回环地址打开", "bad");
      return;
    }
    if (btn) btn.disabled = true;
    setStatus("mic-status", "正在请求麦克风权限…");
    var stream = null;
    try {
      // 先查权限状态，能提前告诉用户是"没授权"还是"系统层面被关"，
      // 避免只看到一个 NotAllowedError 无从下手。
      var perm = "未知";
      if (navigator.permissions && navigator.permissions.query) {
        try {
          var p = await navigator.permissions.query({ name: "microphone" });
          perm = p.state;
        } catch (err) {
          /* 部分浏览器不支持 microphone 这个权限名，忽略 */
        }
      }
      var sel = $("mic-device");
      var deviceId = sel && sel.value ? sel.value : "";
      var constraints = {
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
      };
      if (deviceId) constraints.deviceId = { exact: deviceId };
      stream = await navigator.mediaDevices.getUserMedia({ audio: constraints });
      await refreshMicDevices();
      var ctx = ensureCtx();
      var track = stream.getAudioTracks()[0];
      var settings = track && track.getSettings ? track.getSettings() : {};
      var src = ctx.createMediaStreamSource(stream);
      var analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      src.connect(analyser);
      var buf = new Float32Array(analyser.fftSize);

      setStatus("mic-status", "正在听…请说一句话（4 秒内）", "ok");
      var t0 = nowMs();
      var onset = null;
      var peak = 0;
      var frames = 0;
      await new Promise(function (resolve) {
        var deadline = t0 + 4000;
        function tick() {
          analyser.getFloatTimeDomainData(buf);
          var sum = 0;
          for (var i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
          var rms = Math.sqrt(sum / buf.length);
          if (rms > peak) peak = rms;
          frames++;
          if (onset === null && rms > 0.02) onset = nowMs() - t0;
          if (onset !== null || nowMs() > deadline) {
            resolve();
            return;
          }
          requestAnimationFrame(tick);
        }
        tick();
      });

      stream.getTracks().forEach(function (t) {
        t.stop();
      });
      stream = null;

      state.mic = {
        sampleRate: ctx.sampleRate,
        onsetMs: onset,
        peakRms: peak,
        frames: frames,
        baseLatency: ctx.baseLatency || null,
        permission: perm,
        deviceId: settings.deviceId || "",
        deviceLabel: track && track.label ? track.label : "已授权",
      };
      if (onset !== null) {
        addSpan("capture", "browser", onset, "ok", { source: "mic", threshold_rms: 0.02, backend: state.backend });
        record("麦克风起音延迟", round(onset) + " ms", "从点击到检测到人声（阈值 RMS 0.02）");
      } else {
        record("麦克风起音延迟", "超时未检测到人声", "4 秒内没有超过阈值：检查麦克风是否静音、输入设备选错、或环境噪声");
      }
      metricList("mic-metrics", [
        ["采样率", state.mic.sampleRate + " Hz"],
        ["权限状态", perm === "granted" ? "已允许" : perm === "denied" ? "已拒绝" : perm],
        ["检测到人声", onset !== null ? "是" : "否"],
        ["起音延迟", onset !== null ? round(onset) + " ms" : "-"],
        ["峰值 RMS", round(peak, 3)],
        ["音频基础延迟", ctx.baseLatency ? round(ctx.baseLatency * 1000) + " ms" : "浏览器未提供"],
      ]);
      setStatus("mic-status", onset !== null ? "采集正常" : "未检测到人声", onset !== null ? "ok" : "warn");
    } catch (err) {
      var msg = friendly(err);
      setStatus("mic-status", "麦克风不可用：" + msg, "bad");
      record("麦克风起音延迟", "不可用", msg);
      showBanner(msg, "bad");
    } finally {
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      if (btn) btn.disabled = false;
    }
  }

  /* ---------------- ① 语音链路（官方 2 秒口径） ---------------- */
  // 一次测量 = 按住说话 → 松开（speech_end）→ ASR → /api/chat → TTS → 播放（first_audio）。
  // 所有时间都以本次 run 的 t0 = 按下按钮为基准，用 performance.now() 计算偏移，
  // 这样报表能直接用 first_audio_at_ms - speech_end.start_ms 得到官方的"话音结束→首音"。
  var chain = {
    active: false,
    pending: false,
    stopRequested: false,
    t0: 0,
    eos: 0,
    runId: "",
    stream: null,
    recorder: null,
    chunks: [],
    raf: 0,
    // 本次 run 是否预热（不计入统计）/ 是否故障演示（不计入统计）
    warmup: false,
    demo: false,
    // "real" = Vosk + edge-tts；"mock" = 本地假实现
    mode: "mock",
    asrStream: null,
  };

  function pickMime() {
    var candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
    if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) return "";
    for (var i = 0; i < candidates.length; i++) {
      if (MediaRecorder.isTypeSupported(candidates[i])) return candidates[i];
    }
    return "";
  }

  function abortSignal(ms) {
    if (!window.AbortController) return undefined;
    var c = new AbortController();
    setTimeout(function () { c.abort(); }, ms);
    return c.signal;
  }

  /* ---------------- 真实语音：WAV 录音 ---------------- */
  // 真实 ASR（Vosk）只吃 16k/16bit/单声道 WAV，所以这里用 WebAudio 抓 PCM，
  // 重采样到 16k 后自己编码 WAV；mock 链路仍保留 MediaRecorder，互不影响。
  var wavCapture = { stream: null, ctx: null, source: null, processor: null, gain: null, chunks: [], rate: 0 };

  function mergeFloat(chunks) {
    var length = 0;
    var i;
    for (i = 0; i < chunks.length; i++) length += chunks[i].length;
    var out = new Float32Array(length);
    var offset = 0;
    for (i = 0; i < chunks.length; i++) {
      out.set(chunks[i], offset);
      offset += chunks[i].length;
    }
    return out;
  }

  function resampleTo16k(samples, sourceRate) {
    var target = 16000;
    if (sourceRate === target) return samples;
    var ratio = sourceRate / target;
    var length = Math.round(samples.length / ratio);
    var out = new Float32Array(length);
    for (var i = 0; i < length; i++) {
      var pos = i * ratio;
      var left = Math.floor(pos);
      var right = Math.min(left + 1, samples.length - 1);
      var w = pos - left;
      out[i] = samples[left] * (1 - w) + samples[right] * w;
    }
    return out;
  }

  function encodeWav(samples, sampleRate) {
    var buffer = new ArrayBuffer(44 + samples.length * 2);
    var view = new DataView(buffer);
    function writeStr(offset, s) {
      for (var i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
    }
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, samples.length * 2, true);
    var offset = 44;
    for (var j = 0; j < samples.length; j++) {
      var v = Math.max(-1, Math.min(1, samples[j]));
      view.setInt16(offset, v < 0 ? v * 0x8000 : v * 0x7fff, true);
      offset += 2;
    }
    return new Uint8Array(buffer);
  }

  function bytesToBase64(bytes) {
    var binary = "";
    var block = 0x8000;
    for (var i = 0; i < bytes.length; i += block) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + block));
    }
    return window.btoa(binary);
  }

  function base64ToBytes(b64) {
    var binary = window.atob(b64 || "");
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }

  async function startWavCapture() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("当前浏览器不支持麦克风录音");
    }
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx || !Ctx.prototype.createScriptProcessor) {
      throw new Error("当前浏览器不支持 WAV 录音（ScriptProcessor）");
    }
    var stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
    var ctx = new Ctx();
    await ctx.resume();
    var source = ctx.createMediaStreamSource(stream);
    var processor = ctx.createScriptProcessor(4096, 1, 1);
    var gain = ctx.createGain();
    gain.gain.value = 0; // 不把麦克风回放出来
    var chunks = [];
    processor.onaudioprocess = function (event) {
      var chunk = new Float32Array(event.inputBuffer.getChannelData(0));
      chunks.push(chunk);
      if (chain.asrStream) asrStreamPush(chunk, ctx.sampleRate);
    };
    source.connect(processor);
    processor.connect(gain);
    gain.connect(ctx.destination);
    wavCapture = { stream: stream, ctx: ctx, source: source, processor: processor, gain: gain, chunks: chunks, rate: ctx.sampleRate };
  }

  async function stopWavCapture() {
    var cap = wavCapture;
    wavCapture = { stream: null, ctx: null, source: null, processor: null, gain: null, chunks: [], rate: 0 };
    if (!cap.ctx) return null;
    try {
      cap.processor.onaudioprocess = null;
      cap.source.disconnect();
      cap.processor.disconnect();
      cap.gain.disconnect();
    } catch (err) {
      /* 断开失败不影响取数据 */
    }
    if (cap.stream) cap.stream.getTracks().forEach(function (t) { t.stop(); });
    var samples = mergeFloat(cap.chunks);
    var rate = cap.rate || 48000;
    try { await cap.ctx.close(); } catch (err) { /* 忽略 */ }
    if (!samples.length) return null;
    var wav = encodeWav(resampleTo16k(samples, rate), 16000);
    return {
      base64: bytesToBase64(wav),
      durationMs: Math.round((samples.length / rate) * 1000),
      sampleRate: rate,
    };
  }

  function useRealVoice() {
    return !!(state.realVoice && state.realVoice.enabled && state.realVoice.available);
  }

  /* ---------------- 真实语音：流式 ASR + 浏览器 TTS ---------------- */
  function pcm16Base64(samples, sourceRate) {
    var merged = resampleTo16k(samples, sourceRate);
    var pcm = new Int16Array(merged.length);
    for (var i = 0; i < merged.length; i++) {
      var v = Math.max(-1, Math.min(1, merged[i]));
      pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    return bytesToBase64(new Uint8Array(pcm.buffer));
  }

  function asrStreamBegin(runId) {
    chain.asrStream = {
      runId: runId,
      queue: Promise.resolve(),
      error: null,
      buf: [],
      len: 0,
      rate: 48000,
      started: nowMs(),
    };
  }

  async function asrStreamPost(payload) {
    var resp = await fetch("/api/asr-chunk", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Run-Id": chain.asrStream.runId },
      body: JSON.stringify(payload),
      signal: abortSignal(10000),
    });
    var data = await resp.json();
    if (!resp.ok || !data.ok) throw new Error(data.error || "流式识别 HTTP " + resp.status);
    return data;
  }

  function asrStreamEnqueue(samples, rate) {
    var stream = chain.asrStream;
    if (!stream) return;
    var b64 = pcm16Base64(samples, rate);
    stream.queue = stream.queue
      .then(function () {
        return asrStreamPost({ run_id: stream.runId, pcm_base64: b64, final: false });
      })
      .catch(function (err) {
        stream.error = stream.error || err;
      });
  }

  function asrStreamPush(samples, rate) {
    var stream = chain.asrStream;
    if (!stream) return;
    stream.rate = rate;
    stream.buf.push(samples);
    stream.len += samples.length;
    // 约 160ms 发一块，兼顾实时性与请求数。
    if ((stream.len * 1000) / rate >= 160) {
      var merged = mergeFloat(stream.buf);
      stream.buf = [];
      stream.len = 0;
      asrStreamEnqueue(merged, rate);
    }
  }

  async function asrStreamFinish() {
    var stream = chain.asrStream;
    if (!stream) return { text: "", ms: 0 };
    var eos = nowMs();
    if (stream.buf.length) {
      var merged = mergeFloat(stream.buf);
      stream.buf = [];
      stream.len = 0;
      asrStreamEnqueue(merged, stream.rate || 48000);
    }
    await stream.queue;
    if (stream.error) throw stream.error;
    var data = await asrStreamPost({ run_id: stream.runId, pcm_base64: "", final: true });
    return { text: String(data.text || "").trim(), ms: Math.max(0, nowMs() - eos) };
  }

  function speakBrowser(text) {
    return new Promise(function (resolve, reject) {
      if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
        reject(new Error("当前浏览器不支持本地语音合成"));
        return;
      }
      var utter = new SpeechSynthesisUtterance(text);
      utter.lang = "zh-CN";
      utter.rate = 1.0;
      var done = false;
      var estimated = false;
      function finish() {
        if (done) return;
        done = true;
        resolve({ at: nowMs(), estimated: estimated });
      }
      utter.onstart = function () { finish(); };
      utter.onerror = function (event) {
        if (done) return;
        done = true;
        reject(new Error("本地语音合成失败：" + ((event && event.error) || "unknown")));
      };
      try {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(utter);
      } catch (err) {
        if (!done) {
          done = true;
          reject(err);
        }
        return;
      }
      // 某些浏览器不触发 onstart：最多等 1.2s，按估算首音继续，并在埋点里标 estimated。
      setTimeout(function () {
        if (!done) {
          estimated = true;
          finish();
        }
      }, 1200);
    });
  }

  function setLevel(pct) {
    var bar = $("chain-level-bar");
    if (bar) bar.style.width = Math.max(0, Math.min(100, pct)) + "%";
  }

  async function chainStart() {
    if (chain.active || chain.pending) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showBanner("此环境不支持麦克风（需要本机 127.0.0.1 或 https）。", "bad");
      return;
    }
    if (!window.isSecureContext) {
      showBanner("当前不是安全上下文：请用 http://127.0.0.1:8765/ 或本机回环地址打开页面。", "bad");
      return;
    }
    if (state.backend === "unknown") {
      // 页面刚打开就按住说话时，配置可能还没回来；先补一次，
      // 否则 span 会缺 backend 标记，报表只能按"未标注"处理。
      await initConfigAndStatus();
    }
    var btn = $("btn-chain");
    chain.pending = true;
    chain.stopRequested = false;
    chain.runId = "run-" + Math.random().toString(16).slice(2, 10);
    chain.t0 = nowMs();
    chain.chunks = [];
    chain.eos = 0;
    chain.demo = false;
    // 预热只按"成功完成的语音 run"计数，失败重试不会白白消耗预热次数。
    chain.warmup = state.warmup.done < state.warmup.target;
    chain.mode = useRealVoice() ? "real" : "mock";
    showBanner("");
    try {
      var sel = $("mic-device");
      var deviceId = sel && sel.value ? sel.value : "";
      var constraints = { echoCancellation: false, noiseSuppression: false, autoGainControl: false };
      if (deviceId) constraints.deviceId = { exact: deviceId };
      var analyser;
      if (chain.mode === "real") {
        asrStreamBegin(chain.runId);
        await startWavCapture();
        await refreshMicDevices();
        if (chain.stopRequested) {
          chain.pending = false;
          chain.active = true;
          await chainStop();
          return;
        }
        analyser = wavCapture.ctx.createAnalyser();
        analyser.fftSize = 1024;
        wavCapture.source.connect(analyser);
      } else {
        chain.stream = await navigator.mediaDevices.getUserMedia({ audio: constraints });
        await refreshMicDevices();
        if (chain.stopRequested) {
          // 用户按下后很快松开（权限弹窗还没关）：按"极短一句话"处理，
          // 不能让麦克风一直开着。
          chain.pending = false;
          chain.active = true;
          await chainStop();
          return;
        }

        if (window.MediaRecorder) {
          var mime = pickMime();
          try {
            chain.recorder = new MediaRecorder(chain.stream, mime ? { mimeType: mime } : undefined);
          } catch (err) {
            chain.recorder = new MediaRecorder(chain.stream);
          }
          chain.recorder.ondataavailable = function (e) {
            if (e.data && e.data.size) chain.chunks.push(e.data);
          };
          chain.recorder.start();
        } else {
          // 没有 MediaRecorder 也能测链路：ASR 会收到 JSON 占位请求，数值仍可参考。
          chain.recorder = null;
        }

        var ctx = ensureCtx();
        var src = ctx.createMediaStreamSource(chain.stream);
        analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
        src.connect(analyser);
      }
      var buf = new Float32Array(analyser.fftSize);
      (function loop() {
        analyser.getFloatTimeDomainData(buf);
        var sum = 0;
        for (var i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
        var rms = Math.sqrt(sum / buf.length);
        setLevel(rms * 400); // 0.25 峰值约满格，够看电平即可
        chain.raf = requestAnimationFrame(loop);
      })();

      chain.active = true;
      chain.pending = false;
      if (btn) {
        btn.classList.add("recording");
        btn.textContent = "松开结束";
      }
      setStatus(
        "chain-status",
        chain.warmup ? "正在录音…（预热 " + (state.warmup.done + 1) + "/" + state.warmup.target + "，不计入统计）" : "正在录音…说完松开",
        "ok"
      );
    } catch (err) {
      chain.pending = false;
      var msg = friendly(err);
      showBanner(msg, "bad");
      setStatus("chain-status", "麦克风不可用：" + msg, "bad");
      if (chain.mode === "real") stopWavCapture();
      cleanupChainMedia();
    }
  }

  async function chainStop() {
    if (chain.pending && !chain.active) {
      // 还没拿到麦克风就松开了：标记一下，等 chainStart 完成后再收尾
      chain.stopRequested = true;
      return;
    }
    if (!chain.active) return;
    chain.active = false;
    var btn = $("btn-chain");
    var eos = nowMs(); // 松开按钮 = 话音结束，官方计时起点
    chain.eos = eos;
    if (btn) {
      btn.disabled = true;
      btn.classList.remove("recording");
      btn.textContent = "处理中…";
    }
    setStatus("chain-status", "正在走链路…");
    try {
      var captured = null;
      var streamText = "";
      var streamMs = 0;
      if (chain.mode === "real") {
        captured = await stopWavCapture();
        if (chain.raf) {
          cancelAnimationFrame(chain.raf);
          chain.raf = 0;
        }
        setLevel(0);
        try {
          var streamed = await asrStreamFinish();
          streamText = streamed.text;
          streamMs = Math.max(0, nowMs() - eos);
        } catch (err) {
          // 流式识别失败时保留整段录音，后面退回一次性识别。
          showBanner("流式识别失败，改用整段识别：" + friendly(err), "warn");
        }
        if (!captured || !captured.base64 || captured.durationMs < 200) {
          showBanner("录音太短或为空：请按住按钮说完整一句话再松开。", "bad");
          setStatus("chain-status", "录音太短，未发送", "bad");
          return;
        }
      } else if (chain.recorder && chain.recorder.state !== "inactive") {
        await new Promise(function (resolve) {
          var settled = false;
          chain.recorder.onstop = function () {
            if (settled) return;
            settled = true;
            resolve();
          };
          try {
            chain.recorder.stop();
          } catch (err) {
            settled = true;
            resolve();
          }
          setTimeout(function () {
            if (settled) return;
            settled = true;
            resolve();
          }, 800);
        });
      }
      cleanupChainMedia();
      addSpan(
        "speech_end",
        "browser",
        0,
        "ok",
        {
          marker: true,
          backend: chain.mode === "real" ? "real" : state.backend,
          source: chain.mode === "real" ? "real_voice" : "push_to_talk",
          warmup: chain.warmup,
          demo: chain.demo,
        },
        eos - chain.t0,
        chain.runId
      );
      if (chain.mode === "real") {
        await runRealChain(eos, streamText, captured, streamMs);
      } else {
        await runChain(eos, false);
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "按住说话（松开发送）";
      }
    }
  }

  function cleanupChainMedia() {
    if (chain.stream) {
      chain.stream.getTracks().forEach(function (t) { t.stop(); });
      chain.stream = null;
    }
    if (chain.raf) {
      cancelAnimationFrame(chain.raf);
      chain.raf = 0;
    }
    setLevel(0);
  }

  function renderChainSteps(rows) {
    var el = $("chain-steps");
    if (!el) return;
    el.innerHTML = rows
      .map(function (r) {
        return (
          "<li><span>" + esc(r.name) + "</span><span class=\"v\">" +
          (r.dur === null ? "-" : round(r.dur) + " ms") + "</span></li>"
        );
      })
      .join("");
  }

  function showMockFallback(eos) {
    state.pendingFallback = { eos: eos };
    var btn = $("btn-chain-fallback");
    if (btn) btn.hidden = false;
  }

  /* ---------------- ①-真实：流式 Vosk + 真实 LLM + 浏览器/edge-tts ---------------- */
  async function runRealChain(eos, question, captured, streamAsrMs) {
    var t0 = chain.t0;
    var runId = chain.runId;
    var rows = [];
    var reqStart = nowMs();
    showBanner("");
    setStatus("chain-status", question ? "真实回答生成中…" : "真实语音识别中…");
    try {
      var useStreamAsr = !!question;
      var body = useStreamAsr
        ? { question: question, run_id: runId }
        : { audio_base64: captured ? captured.base64 : "", run_id: runId };
      var resp = await fetch("/api/voice-query", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Run-Id": runId },
        body: JSON.stringify(body),
        signal: abortSignal(30000),
      });
      var data = await resp.json();
      if (!resp.ok || !data.ok) {
        throw new Error(data.error || "真实语音服务返回 HTTP " + resp.status);
      }
      var backend = data.backend === "real" ? "real" : "mixed";
      var timing = data.timing_ms || {};
      var asrD = useStreamAsr ? Math.max(0, Number(streamAsrMs) || 0) : Number(timing.asr) || 0;
      var llmD = Number(timing.llm) || 0;
      var tfD = Number(timing.tts_first_audio) || 0;
      var tdD = Number(timing.tts_full) || 0;
      var asrStart = eos - t0;
      var hasServerAudio = data.audio_format !== "none" && !!data.audio_base64;
      var estimated = false;
      var audioBuf = null;
      var firstAudio = 0;

      // 分环节 span：由页面按真实偏移写，服务端只返回耗时，避免重复计数。
      function addServer(name, startMs, durMs, attrs) {
        addSpan(name, "server", durMs, "ok", Object.assign({
          side: "server",
          derived: true,
          backend: backend,
          provider: data.provider || "unknown",
        }, attrs || {}), startMs, runId);
        rows.push({ name: name, dur: durMs });
      }
      addServer("asr", asrStart, asrD, useStreamAsr ? { engine: "vosk-stream", stream: true } : { engine: "vosk" });
      addServer("llm", asrStart + asrD, llmD, { degraded: !!data.degraded });

      if (hasServerAudio) {
        // 兼容 edge-tts：整段 MP3 回来后再播放（会慢一些，但保留音色）。
        var bytes = base64ToBytes(data.audio_base64);
        var ctx = ensureCtx();
        audioBuf = await ctx.decodeAudioData(bytes.buffer);
        var src = ctx.createBufferSource();
        src.buffer = audioBuf;
        src.connect(ctx.destination);
        var tStart = nowMs();
        var hasOut = typeof ctx.outputLatency === "number" && isFinite(ctx.outputLatency);
        var outMs = hasOut ? ctx.outputLatency * 1000 : ctx.baseLatency ? ctx.baseLatency * 1000 : 0;
        estimated = !hasOut;
        src.start();
        firstAudio = tStart + outMs;
        addServer("tts_first_byte", asrStart + asrD + llmD, tfD, { engine: "edge-tts" });
        addServer("tts_done", asrStart + asrD + llmD, tdD, { engine: "edge-tts" });
      } else {
        // 浏览器本地 TTS：不传音频，首音由 onstart 给出。
        var spoken = await speakBrowser(data.text || "");
        firstAudio = spoken.at;
        estimated = !!spoken.estimated;
      }
      renderChainSteps(rows);

      addSpan(
        "playback",
        "browser",
        firstAudio - reqStart,
        "ok",
        {
          side: "client",
          backend: backend,
          first_audio_at_ms: firstAudio - t0,
          estimated: estimated,
          audio_duration_ms: audioBuf ? round(audioBuf.duration * 1000) : null,
          tts_engine: hasServerAudio ? "edge-tts" : "browser",
          source: "real_voice",
        },
        reqStart - t0,
        runId
      );
      rows.push({ name: "playback", dur: firstAudio - reqStart });
      renderChainSteps(rows);

      var tPaint = await new Promise(function (resolve) {
        requestAnimationFrame(function () { resolve(nowMs()); });
      });
      addSpan("render", "browser", Math.max(0, tPaint - firstAudio), "ok", {
        backend: backend,
        source: "real_voice",
      }, tPaint - t0, runId);

      // 如果回答实际是本地兜底，把锚点也改成 mixed，避免报表把它当 real
      if (backend !== "real") {
        for (var i = state.spans.length - 1; i >= 0; i--) {
          var s = state.spans[i];
          if (s.run_id === runId && s.name === "speech_end") {
            s.attrs = s.attrs || {};
            s.attrs.backend = "mixed";
            break;
          }
        }
      }

      var voiceMs = firstAudio - eos;
      var official = state.config && state.config.budget ? state.config.budget.official || {} : {};
      var target = official.e2e_voice;
      var verdict;
      if (chain.warmup) {
        verdict = "预热（不计入统计）";
      } else if (backend !== "real") {
        verdict = "混合后端，仅参考";
      } else if (target) {
        verdict = voiceMs <= target ? "达标" : "超目标";
      } else {
        verdict = "目标未配置";
      }
      var warmupNo = chain.warmup ? state.warmup.done + 1 : state.warmup.done;
      state.chain = {
        runId: runId,
        mode: "real",
        eosMs: round(eos - t0),
        firstAudioMs: round(firstAudio - t0),
        voiceMs: round(voiceMs),
        verdict: verdict,
        degraded: !!data.degraded,
        backend: backend,
        provider: data.provider || "unknown",
        asrText: data.original_question || "",
        answer: data.text || "",
        recordingMs: captured ? captured.durationMs : null,
        timing: timing,
        warmup: !!chain.warmup,
        demo: !!chain.demo,
        warmupNo: chain.warmup ? warmupNo : null,
        steps: rows,
      };
      if (chain.warmup) {
        state.warmup.done += 1;
        renderWarmupStatus();
      }
      var msEl = $("chain-ms");
      if (msEl) msEl.textContent = round(voiceMs);
      var verdictEl = $("chain-verdict");
      if (verdictEl) {
        verdictEl.textContent = verdict;
        verdictEl.className = "verdict " + (verdict === "达标" ? "ok" : verdict === "超目标" ? "bad" : "warn");
      }
      var answerEl = $("chain-answer");
      if (answerEl) answerEl.textContent = data.text || "";
      metricList("chain-metrics", [
        ["话音结束（相对按下）", round(eos - t0) + " ms"],
        ["首音（相对按下）", round(firstAudio - t0) + " ms"],
        ["话音结束 → 首音", round(voiceMs) + " ms"],
        ["识别文字", data.original_question || "-"],
        ["回答提供方", (data.provider || "-") + (backend === "real" ? "" : "（混合/降级）")],
        ["服务端 ASR / 回答 / TTS首音", round(asrD) + " / " + round(llmD) + " / " + round(tfD) + " ms"],
        ["本次是否计入", chain.warmup ? "预热第 " + warmupNo + " 次，不计入" : (backend === "real" ? "计入 real 达标比例" : "混合后端，不计入")],
        ["输出延迟是否估算", estimated ? "是（浏览器未提供 outputLatency）" : "否"],
      ]);
      record(chain.warmup ? "话音结束→TTS首音（预热）" : "话音结束→TTS首音", round(voiceMs) + " ms", verdict + "；run " + runId);
      setStatus("chain-status", "完成：" + round(voiceMs) + " ms（" + verdict + "）", "ok");
      await reportSpans();
    } catch (err) {
      var msg = friendly(err);
      if (err && err.name === "AbortError") msg = "请求超时：真实语音服务可能未就绪。";
      // 失败尝试只有 speech_end、没有首音；标记 demo 后报表不会把它算成“锚点缺失”。
      for (var fi = state.spans.length - 1; fi >= 0; fi--) {
        var fs = state.spans[fi];
        if (fs.run_id === runId && fs.name === "speech_end") {
          fs.attrs = fs.attrs || {};
          fs.attrs.demo = true;
          fs.attrs.failed = true;
          fs.attrs.error = String(msg).slice(0, 120);
          break;
        }
      }
      showBanner("真实语音失败：" + msg + "。点「用 mock 重试」可以先保证演示继续。", "bad");
      setStatus("chain-status", "真实语音中断：" + msg, "bad");
      record("话音结束→TTS首音（真实）", "失败", msg);
      showMockFallback(eos);
    }
  }

  async function runChain(eos, forcedFault) {
    var t0 = chain.t0;
    var runId = chain.runId;
    var rows = [];
    var faultQuery = forcedFault ? "?mode=http500" : "";
    showBanner("");

    function track(name, startOff, dur, status, attrs) {
      // 链路各环节统一带上 run 级标记：预热/演示数据整条 run 都不进统计。
      var a = attrs || {};
      if (chain.warmup) a.warmup = true;
      if (chain.demo) a.demo = true;
      addSpan(name, "browser", dur, status, a, startOff, runId);
      rows.push({ name: name, dur: dur });
      renderChainSteps(rows);
    }

    var asrText = "";
    var chat = null;
    try {
      // ---- 1) ASR ----
      if (!forcedFault) {
        var asr0 = nowMs();
        var fd = new FormData();
        if (chain.chunks.length) {
          fd.append("audio", new Blob(chain.chunks, { type: "audio/webm" }), "speech.webm");
          fd.append("format", "wav"); // mock 只用于占位，真实 ASR 接进来后按实际格式传
        } else {
          fd.append("format", "wav");
        }
        fd.append("sample_rate", "16000");
        fd.append("language", "zh");
        setStatus("chain-status", "识别中…");
        var asrResp = await fetch("/api/asr", {
          method: "POST",
          headers: { "X-Run-Id": runId },
          body: fd,
          signal: abortSignal(10000),
        });
        if (!asrResp.ok) throw new Error("ASR HTTP " + asrResp.status);
        var asr = await asrResp.json();
        var asr1 = nowMs();
        asrText = String(asr.text || "").trim();
        track("asr", asr0 - t0, asr1 - asr0, "ok", { side: "client", backend: state.backend, mock: true });
      }

      // ---- 2) 问答（主备/降级都在服务端完成） ----
      var chat0 = nowMs();
      setStatus("chain-status", forcedFault ? "模拟网络故障…" : "生成回答…");
      var chatResp = await fetch("/api/chat" + faultQuery, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Run-Id": runId },
        body: JSON.stringify({ prompt: asrText || "请讲一讲这一页的故事", run_id: runId }),
        signal: abortSignal(15000),
      });
      chat = await chatResp.json();
      var chat1 = nowMs();
      track("llm", chat0 - t0, chat1 - chat0, chat.degraded ? "degraded" : "ok", {
        side: "client",
        backend: state.backend,
        provider: chat.provider || "-",
        degraded: !!chat.degraded,
        forced: forcedFault,
      });
      if (chat.degraded) {
        showBanner(chat.message || "网络有点不稳定，先用备用内容继续。", "warn");
      }
      var answer = String(chat.text || "").trim();
      if (!answer) throw new Error("服务没有返回可播文本");

      // ---- 3) TTS：首包与合成完成分开记 ----
      var tts0 = nowMs();
      setStatus("chain-status", "语音合成…");
      var ttsResp = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Run-Id": runId },
        body: JSON.stringify({ text: answer, voice_id: "xiaomei", format: "wav", sample_rate: 24000 }),
        signal: abortSignal(15000),
      });
      if (!ttsResp.ok) throw new Error("TTS HTTP " + ttsResp.status);
      var headerFirst = parseFloat(ttsResp.headers.get("X-TTS-First-Byte-Ms") || "0");
      var tHeaders = nowMs();
      track("tts_first_byte", tts0 - t0, tHeaders - tts0, "ok", {
        side: "client",
        backend: state.backend,
        server_ms: headerFirst,
      });
      var ab = await ttsResp.arrayBuffer();
      var tBody = nowMs();
      track("tts_done", tts0 - t0, tBody - tts0, "ok", { side: "client", backend: state.backend });

      // ---- 4) 播放：真正出声的时刻 = start() + 输出缓冲 ----
      var ctx = ensureCtx();
      var audioBuf = await ctx.decodeAudioData(ab);
      var src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(ctx.destination);
      var tStart = nowMs();
      // outputLatency 是浏览器给出的设备输出缓冲估计；没有就退回 baseLatency，
      // 再没有就按 0 算并标 estimated=true —— 宁可标注不确定，也不要漏掉这段。
      var hasOut = typeof ctx.outputLatency === "number" && isFinite(ctx.outputLatency);
      var outMs = hasOut ? ctx.outputLatency * 1000 : ctx.baseLatency ? ctx.baseLatency * 1000 : 0;
      var estimated = !hasOut;
      src.start();
      var firstAudio = tStart + outMs;
      track("playback", tts0 - t0, firstAudio - tts0, "ok", {
        side: "client",
        backend: state.backend,
        first_audio_at_ms: firstAudio - t0,
        estimated: estimated,
        audio_duration_ms: round(audioBuf.duration * 1000),
      });

      // ---- 5) 画面更新（不影响 2 秒口径，只作体验参考） ----
      var answerEl = $("chain-answer");
      if (answerEl) answerEl.textContent = answer;
      var tPaint = await new Promise(function (resolve) {
        requestAnimationFrame(function () { resolve(nowMs()); });
      });
      track("render", tPaint - t0, Math.max(0, tPaint - firstAudio), "ok", { backend: state.backend });

      var voiceMs = firstAudio - eos; // 官方口径：话音结束 → 首音
      var official = state.config && state.config.budget ? state.config.budget.official || {} : {};
      var target = official.e2e_voice;
      var verdict;
      if (chain.warmup) {
        verdict = "预热（不计入统计）";
      } else if (state.backend === "mock") {
        verdict = "mock 后端，仅参考";
      } else if (target) {
        verdict = voiceMs <= target ? "达标" : "超目标";
      } else {
        verdict = "目标未配置";
      }
      var warmupNo = chain.warmup ? state.warmup.done + 1 : state.warmup.done;
      state.chain = {
        runId: runId,
        eosMs: round(eos - t0),
        firstAudioMs: round(firstAudio - t0),
        voiceMs: round(voiceMs),
        verdict: verdict,
        degraded: !!chat.degraded,
        backend: state.backend,
        warmup: !!chain.warmup,
        demo: !!chain.demo,
        warmupNo: chain.warmup ? warmupNo : null,
        steps: rows,
      };
      // 只有完整跑通（拿到首音）的语音 run 才消耗一次预热名额。
      if (chain.warmup) {
        state.warmup.done += 1;
        renderWarmupStatus();
      }
      var msEl = $("chain-ms");
      if (msEl) msEl.textContent = round(voiceMs);
      var verdictEl = $("chain-verdict");
      if (verdictEl) {
        verdictEl.textContent = verdict;
        verdictEl.className =
          "verdict " +
          (verdict === "达标" ? "ok" : verdict === "超目标" ? "bad" : "warn");
      }
      var asrRow = rows.filter(function (r) { return r.name === "asr"; })[0];
      metricList("chain-metrics", [
        ["话音结束（相对按下）", round(eos - t0) + " ms"],
        ["首音（相对按下）", round(firstAudio - t0) + " ms"],
        ["话音结束 → 首音", round(voiceMs) + " ms"],
        ["本次是否计入", chain.warmup ? "预热第 " + warmupNo + " 次，不计入" : "计入达标比例"],
        ["ASR", asrRow ? round(asrRow.dur) + " ms（mock）" : "未测"],
        ["问答提供方", (chat.provider || "-") + (chat.degraded ? "（已降级）" : "")],
        ["输出延迟是否估算", estimated ? "是（浏览器未提供 outputLatency）" : "否"],
        ["回答", answer.length > 40 ? answer.slice(0, 40) + "…" : answer],
      ]);
      record(
        chain.warmup ? "话音结束→TTS首音（预热）" : "话音结束→TTS首音",
        round(voiceMs) + " ms",
        verdict + "；run " + runId
      );
      setStatus(
        "chain-status",
        "完成：" + round(voiceMs) + " ms" + (chain.warmup ? "（预热，不计入统计）" : "（已计入统计）"),
        "ok"
      );
      await reportSpans(); // 自动入库，少一步点击
    } catch (err) {
      var msg = friendly(err);
      if (err && err.name === "AbortError") msg = "请求超时：服务可能未启动或上游无响应。";
      showBanner(msg, "bad");
      setStatus("chain-status", "链路中断：" + msg, "bad");
      record("话音结束→TTS首音", "失败", msg);
      // 失败也要留痕，便于报表看错误率；不编造首音时间。
      if (rows.length === 0) track("asr", 0, 0, "error", { backend: state.backend, error: msg.slice(0, 120) });
    } finally {
      setLevel(0);
    }
  }

  async function runMockFallback() {
    if (!state.pendingFallback) return;
    var eos = state.pendingFallback.eos;
    state.pendingFallback = null;
    var btn = $("btn-chain-fallback");
    if (btn) btn.hidden = true;
    chain.mode = "mock";
    chain.demo = true; // 回退样本不计入统计，避免污染 real/mock 比例
    chain.warmup = false;
    showBanner("真实语音不可用，已用 mock 链路重试；本次不计入统计。", "warn");
    await runChain(eos, false);
  }

  async function runFaultDemo() {
    if (chain.active) return;
    var btn = $("btn-chain-fault");
    if (btn) btn.disabled = true;
    try {
      chain.runId = "run-fault-" + Math.random().toString(16).slice(2, 8);
      chain.t0 = nowMs();
      chain.chunks = [];
      chain.demo = true; // 故障演示不计入达标比例，避免故意降级的样本污染统计
      chain.warmup = false;
      chain.mode = "mock";
      addSpan("speech_end", "browser", 0, "ok", { marker: true, backend: state.backend, source: "fault_demo", demo: true }, 0, chain.runId);
      await runChain(chain.t0, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------------- ③ 播放 ---------------- */
  async function playTts() {
    var input = $("tts-text");
    var text = (input && input.value ? input.value : "").trim() || "小兔子把大萝卜分给了森林里的朋友。";
    var btn = $("btn-tts");
    if (btn) btn.disabled = true;
    setStatus("tts-status", "请求合成…");
    var t0 = nowMs();
    try {
      var resp = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text, voice_id: "xiaomei", format: "wav", sample_rate: 24000 }),
      });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      var firstByte = parseFloat(resp.headers.get("X-TTS-First-Byte-Ms") || "0");
      var tHeaders = nowMs();
      var ab = await resp.arrayBuffer();
      var ctx = ensureCtx();
      var audioBuf = await ctx.decodeAudioData(ab);
      var src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(ctx.destination);
      var tStart = nowMs();
      await new Promise(function (resolve) {
        var done = false;
        function finish() {
          if (done) return;
          done = true;
          resolve();
        }
        src.onended = finish;
        src.start();
        setTimeout(finish, 8000);
      });
      var tEnd = nowMs();
      var startupLatency = tStart - t0;
      var totalMs = tEnd - t0;
      var outLatency = ctx.outputLatency !== undefined ? ctx.outputLatency : null;
      state.audio = {
        firstByteMs: firstByte,
        headersMs: tHeaders - t0,
        startupLatencyMs: startupLatency,
        totalMs: totalMs,
        durationMs: audioBuf.duration * 1000,
        sampleRate: audioBuf.sampleRate,
        baseLatencyMs: ctx.baseLatency ? ctx.baseLatency * 1000 : null,
        outputLatencyMs: outLatency ? outLatency * 1000 : null,
      };
      addSpan("tts_first_byte", "server", firstByte, "ok", { mock: true });
      addSpan("playback", "browser", startupLatency, "ok", { audio_duration_ms: round(audioBuf.duration * 1000) });
      record("TTS 首包（mock）", round(firstByte) + " ms", "服务端合成首包；真实 TTS 会显著不同");
      record("播放启动延迟", round(startupLatency) + " ms", "从点击到真正出声（含请求 + 解码 + 启动）");
      metricList("audio-metrics", [
        ["音频时长", round(audioBuf.duration * 1000) + " ms"],
        ["采样率", audioBuf.sampleRate + " Hz"],
        ["首包（响应头）", round(firstByte) + " ms"],
        ["请求到响应头", round(tHeaders - t0) + " ms"],
        ["播放启动", round(startupLatency) + " ms"],
        ["播放完成总计", round(totalMs) + " ms"],
        ["音频基础延迟", ctx.baseLatency ? round(ctx.baseLatency * 1000) + " ms" : "浏览器未提供"],
        ["输出延迟", outLatency ? round(outLatency * 1000) + " ms" : "浏览器未提供"],
      ]);
      setStatus("tts-status", "播放完成", "ok");
    } catch (err) {
      setStatus("tts-status", "播放失败：" + err.message, "bad");
      record("播放启动延迟", "失败", err.message);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------------- ④ 触控校准 ---------------- */
  function renderCalibTable() {
    var tbody = $("calib-table") && $("calib-table").querySelector("tbody");
    if (!tbody) return;
    var rs = state.calib.results;
    tbody.innerHTML = rs.length
      ? rs
          .map(function (r) {
            return (
              "<tr><td>靶位 " + (r.r * 3 + r.c + 1) + "（" + esc(r.pointerType || "-") + "）</td><td>" +
              round(r.err) + "</td><td>" + round(r.pct, 2) + "%</td></tr>"
            );
          })
          .join("")
      : "<tr><td colspan=\"3\">还没有点过靶心</td></tr>";
    var status = $("calib-status");
    if (status) status.textContent = rs.length + " / 9";
  }

  function finishCalib() {
    var rs = state.calib.results;
    if (rs.length < 9) return;
    var errs = rs.map(function (r) { return r.err; });
    var avg = errs.reduce(function (a, b) { return a + b; }, 0) / errs.length;
    var max = Math.max.apply(null, errs);
    record("触控平均偏差", round(avg) + " px", "9 点校准均值（手指/鼠标混合）");
    record("触控最大偏差", round(max) + " px", "9 点校准最大值");
    setStatus("calib-status", "9 / 9 完成", "ok");
  }

  function initCalibration() {
    var grid = $("calib-grid");
    if (!grid) return;
    for (var r = 0; r < 3; r++) {
      for (var c = 0; c < 3; c++) {
        (function (r, c) {
          var cell = document.createElement("div");
          cell.className = "calib-cell";
          var t = document.createElement("button");
          t.type = "button";
          t.className = "calib-target";
          t.setAttribute("aria-label", "靶位 " + (r * 3 + c + 1));
          t.addEventListener("pointerdown", function (e) {
            e.preventDefault();
            var rect = t.getBoundingClientRect();
            var cx = rect.left + rect.width / 2;
            var cy = rect.top + rect.height / 2;
            var err = Math.hypot(e.clientX - cx, e.clientY - cy);
            state.calib.results.push({
              r: r,
              c: c,
              err: err,
              pct: (err / Math.max(rect.width, rect.height)) * 100,
              pointerType: e.pointerType,
            });
            t.classList.add("done");
            t.disabled = true;
            renderCalibTable();
            finishCalib();
          });
          cell.appendChild(t);
          grid.appendChild(cell);
        })(r, c);
      }
    }
    var reset = $("btn-calib-reset");
    if (reset) {
      reset.addEventListener("click", function () {
        state.calib.results = [];
        Array.prototype.forEach.call(grid.querySelectorAll(".calib-target"), function (b) {
          b.classList.remove("done");
          b.disabled = false;
        });
        renderCalibTable();
        setStatus("calib-status", "0 / 9");
      });
    }
    renderCalibTable();
  }

  /* ---------------- ⑤ 手势与多点 ---------------- */
  function initGesture() {
    var pad = $("gesture-pad");
    if (!pad) return;
    var active = {};
    var log = $("gesture-log");

    function pushLog(text) {
      if (!log) return;
      var li = document.createElement("li");
      li.textContent = new Date().toLocaleTimeString() + "  " + text;
      log.insertBefore(li, log.firstChild);
      while (log.children.length > 8) log.removeChild(log.lastChild);
    }

    function refresh() {
      var n = Object.keys(active).length;
      if (n > state.gesture.maxPointers) state.gesture.maxPointers = n;
      pad.classList.toggle("active", n > 0);
      if (n >= 2) {
        setStatus("gesture-status", "已识别双指（" + n + " 点）", "ok");
        record("多点触控", "支持（最多同时 " + state.gesture.maxPointers + " 点）", "双指同按被正确识别");
      } else if (n === 1) {
        setStatus("gesture-status", "识别到单指，再加一根手指");
      } else {
        setStatus("gesture-status", "等待双指");
      }
    }

    pad.addEventListener("pointerdown", function (e) {
      if (pad.setPointerCapture) {
        try { pad.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }
      }
      active[e.pointerId] = e.pointerType;
      pushLog("pointerdown id=" + e.pointerId + " type=" + e.pointerType);
      refresh();
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (name) {
      pad.addEventListener(name, function (e) {
        if (active[e.pointerId] !== undefined) {
          delete active[e.pointerId];
          pushLog(name + " id=" + e.pointerId);
          refresh();
        }
      });
    });
  }

  /* ---------------- ⑥ 帧率 ---------------- */
  async function runFps() {
    var dot = $("fps-dot");
    var btn = $("btn-fps");
    if (!dot) return;
    if (btn) btn.disabled = true;
    setStatus("fps-status", "测量中…（1.5 秒）");
    var deltas = [];
    var last = nowMs();
    var t0 = last;
    await new Promise(function (resolve) {
      function step() {
        var t = nowMs();
        deltas.push(t - last);
        last = t;
        var p = Math.min(1, (t - t0) / 1500);
        dot.style.left = "calc(" + p * 100 + "% - " + p * 20 + "px)";
        if (p < 1) requestAnimationFrame(step);
        else resolve();
      }
      requestAnimationFrame(step);
    });
    deltas.shift();
    var sorted = deltas.slice().sort(function (a, b) { return a - b; });
    function pick(q) {
      if (!sorted.length) return 0;
      return sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * q) - 1))];
    }
    var p50 = pick(0.5);
    var p95 = pick(0.95);
    var dropped = deltas.filter(function (d) { return d > 33.4; }).length;
    var dropRate = deltas.length ? (dropped / deltas.length) * 100 : 0;
    state.fps = { frames: deltas.length, p50: p50, p95: p95, dropRate: dropRate, fps: p50 ? 1000 / p50 : 0 };
    addSpan("render", "browser", p95, "ok", { metric: "frame_p95", frames: deltas.length });
    record("帧间隔 p95", round(p95) + " ms", "越小越好，60fps 约 16.7ms");
    record("掉帧率", round(dropRate) + " %", "帧间隔 > 33ms 记一次掉帧");
    metricList("fps-metrics", [
      ["采样帧数", deltas.length],
      ["帧间隔 p50", round(p50) + " ms"],
      ["帧间隔 p95", round(p95) + " ms"],
      ["估算帧率", round(state.fps.fps) + " fps"],
      ["掉帧率", round(dropRate) + " %"],
    ]);
    setStatus("fps-status", "完成", "ok");
    if (btn) btn.disabled = false;
  }

  /* ---------------- ⑦ 端到端点按 ---------------- */
  function initScene() {
    var scene = $("scene");
    var hitBox = $("hit-box");
    if (!scene || !hitBox) return;

    scene.addEventListener("pointerdown", async function (e) {
      var rect = scene.getBoundingClientRect();
      var x = e.clientX - rect.left;
      var y = e.clientY - rect.top;
      if (x < 0 || y < 0 || x > rect.width || y > rect.height) return;
      var t0 = nowMs();
      setStatus("touch-status", "识别中…");
      try {
        var resp = await fetch("/api/touch-detect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            book_id: "book01",
            page_index: 2,
            x: x,
            y: y,
            viewport: { w: rect.width, h: rect.height, dpr: window.devicePixelRatio || 1 },
            image_size: { w: 1240, h: 930 },
          }),
        });
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        var data = await resp.json();
        var tResp = nowMs();

        if (data.hit && data.objects) {
          var obj = null;
          for (var i = 0; i < data.objects.length; i++) {
            if (data.objects[i].id === data.hit.id) obj = data.objects[i];
          }
          if (obj) {
            var sx = rect.width / 1240;
            var sy = rect.height / 930;
            hitBox.setAttribute("x", obj.bbox[0] * sx);
            hitBox.setAttribute("y", obj.bbox[1] * sy);
            hitBox.setAttribute("width", (obj.bbox[2] - obj.bbox[0]) * sx);
            hitBox.setAttribute("height", (obj.bbox[3] - obj.bbox[1]) * sy);
            hitBox.setAttribute("visibility", "visible");
          }
        } else {
          hitBox.setAttribute("visibility", "hidden");
        }

        var tPaint = await new Promise(function (resolve) {
          requestAnimationFrame(function () {
            resolve(nowMs());
          });
        });
        var total = tPaint - t0;
        addSpan("retrieve", "server", data.took_ms || 0, "ok", { mock_touch: true });
        addSpan("render", "browser", total, "ok", { stage: "tap_to_paint" });

        state.touch = {
          x: round(x),
          y: round(y),
          mapped: data.mapping ? data.mapping.point : null,
          hit: data.hit ? data.hit.label : null,
          respMs: tResp - t0,
          paintMs: total,
        };
        record("点按→画面反馈", round(total) + " ms", data.hit ? "命中「" + data.hit.label + "」" : "未命中任何对象");
        var timing = $("tap-timing");
        if (timing) {
          timing.textContent =
            "点按(" + round(x) + "," + round(y) + ") → " + (data.hit ? data.hit.label : "未命中") + " · " + round(total) + "ms";
        }
        metricList("touch-metrics", [
          ["点按坐标（CSS px）", round(x) + ", " + round(y)],
          ["映射到图像坐标", data.mapping ? round(data.mapping.point[0]) + ", " + round(data.mapping.point[1]) : "-"],
          ["命中对象", data.hit ? data.hit.label : "未命中"],
          ["服务端识别耗时", round(data.took_ms) + " ms（mock）"],
          ["点按→响应", round(tResp - t0) + " ms"],
          ["点按→画面更新", round(total) + " ms"],
        ]);
        setStatus("touch-status", data.hit ? "命中：" + data.hit.label : "未命中，换个位置再点", data.hit ? "ok" : "warn");
      } catch (err) {
        setStatus("touch-status", "识别失败：" + err.message, "bad");
      }
    });
  }

  /* ---------------- 导出 / 上报 / 清空 ---------------- */
  function exportData() {
    var payload = {
      generated_at: new Date().toISOString(),
      run_id: state.runId,
      env: state.env,
      results: state.results,
      mic: state.mic,
      audio: state.audio,
      calib: state.calib.results,
      gesture: state.gesture,
      fps: state.fps,
      touch: state.touch,
      chain: state.chain,
      net: state.net,
      backend: state.backend,
      warmup: state.warmup,
      real_voice: state.realVoice,
      single_machine: state.singleMachine,
      spans: state.spans,
    };
    var blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "probe-" + state.runId + "-" + Date.now() + ".json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
    setStatus("span-status", "已导出 JSON（" + state.spans.length + " 条 span）", "ok");
  }

  async function reportSpans() {
    if (!state.spans.length) {
      setStatus("span-status", "还没有埋点数据，先做几项测试", "warn");
      return;
    }
    // 只上报新增部分：否则每点一次"上报"都会把历史 span 重复写进 JSONL，
    // 报表里的次数和分位数都会被放大。
    var pending = state.spans.slice(state.reportedUpTo);
    if (!pending.length) {
      setStatus("span-status", "没有新的埋点需要上报", "ok");
      return;
    }
    try {
      var resp = await fetch("/api/spans", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ spans: pending }),
      });
      var data = await resp.json();
      state.reportedUpTo = state.spans.length;
      setStatus(
        "span-status",
        "已上报 " + (data.accepted || 0) + " 条，跳过 " + (data.skipped || 0) + " 条 → " + (data.file || ""),
        data.skipped ? "warn" : "ok"
      );
    } catch (err) {
      setStatus("span-status", "上报失败：" + err.message, "bad");
    }
  }

  /* ---------------- 启动 ---------------- */
  function init() {
    function safe(fn, label) {
      try {
        fn();
      } catch (err) {
        // 单块失败不影响整页（无头浏览器里就是靠这个保证 data-probe-ready 一定能打上）
        if (window.console && console.warn) console.warn("[probe] " + label + " 初始化失败", err);
      }
    }

    safe(initEnv, "env");
    safe(initSingleMachine, "single-machine");
    safe(renderWarmupStatus, "warmup");
    safe(function () { initConfigAndStatus(); }, "config");
    safe(function () {
      var b = $("btn-chain");
      if (!b) return;
      // 按住说话：pointerdown 开始，pointerup/cancel 结束；
      // setPointerCapture 保证手指滑出按钮也能收到 pointerup。
      b.addEventListener("pointerdown", function (e) {
        e.preventDefault();
        if (b.setPointerCapture) {
          try { b.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }
        }
        chainStart();
      });
      ["pointerup", "pointercancel"].forEach(function (name) {
        b.addEventListener(name, function (e) {
          e.preventDefault();
          chainStop();
        });
      });
      b.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    }, "chain");
    safe(function () {
      var b = $("btn-chain-fault");
      if (b) b.addEventListener("click", runFaultDemo);
    }, "chain-fault");
    safe(function () {
      var b = $("btn-chain-fallback");
      if (b) b.addEventListener("click", runMockFallback);
    }, "chain-fallback");
    safe(function () {
      var b = $("btn-mic");
      if (b) b.addEventListener("click", startMic);
    }, "mic");
    safe(function () {
      var b = $("btn-tts");
      if (b) b.addEventListener("click", playTts);
    }, "tts");
    safe(initCalibration, "calibration");
    safe(initGesture, "gesture");
    safe(function () {
      var b = $("btn-fps");
      if (b) b.addEventListener("click", runFps);
    }, "fps");
    safe(initScene, "scene");
    safe(function () {
      var b = $("btn-export");
      if (b) b.addEventListener("click", exportData);
    }, "export");
    safe(function () {
      var b = $("btn-report");
      if (b) b.addEventListener("click", reportSpans);
    }, "report");
    safe(function () {
      var b = $("btn-clear");
      if (b) b.addEventListener("click", function () { window.location.reload(); });
    }, "clear");

    safe(renderResults, "results");
    safe(function () {
      var note = $("build-note");
      if (note) note.textContent = "run " + state.runId;
    }, "build-note");

    document.documentElement.dataset.probeReady = "1";
    window.__probe = { state: state, exportData: exportData, reportSpans: reportSpans };
  }

  document.addEventListener("DOMContentLoaded", init);
})();
