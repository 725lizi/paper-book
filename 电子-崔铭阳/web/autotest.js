/* 设备探针自动测试：在无头浏览器里跑一遍可自动化的测量项。
 * 结果写入 <pre id="out"> 并打上 data-autotest-done="1"，供 dump-dom 抓取。
 * 说明：麦克风使用浏览器的模拟设备，数值仅代表"链路通"，不代表真机采集质量。
 */
(function () {
  "use strict";

  var R = {
    env: {},
    results: {},
    spans: [],
    errors: [],
  };

  function now() {
    return performance.now();
  }

  function round(n, d) {
    if (n === null || n === undefined || isNaN(n)) return null;
    return Number(Number(n).toFixed(d === undefined ? 1 : d));
  }

  function record(key, value, unit, note) {
    R.results[key] = { value: round(value, 2), unit: unit || "ms", note: note || "" };
  }

  async function timed(fn) {
    var t0 = now();
    var value = await fn();
    return { ms: now() - t0, value: value };
  }

  async function postJson(url, body) {
    var t0 = now();
    var resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    var raw = await resp.text();
    return { ms: now() - t0, status: resp.status, text: raw };
  }

  function addSpan(name, tier, dur, attrs, startMs, runId, status) {
    R.spans.push({
      v: 1,
      run_id: runId || "autotest-run",
      span_id: "autotest-" + name + "-" + Math.random().toString(16).slice(2, 8),
      parent_id: null,
      name: name,
      tier: tier,
      start_ms: startMs === undefined ? 0 : Number(Number(startMs).toFixed(2)),
      dur_ms: round(dur, 2),
      status: status || "ok",
      attempt: 1,
      ts_wall: new Date().toISOString(),
      attrs: attrs || {},
    });
  }

  /* 语音链路：无头环境没有真实麦克风，EOS 取"测试开始"，
   * 走 ASR → /api/chat → TTS → 播放，验证链路与 2 秒口径的埋点字段。
   * 数据带 backend=mock，报表会标"仅参考"，不会当成真实成绩。
   */
  async function testVoiceChain() {
    var runId = "autotest-voice-" + Date.now();
    var t0 = now(); // 模拟"松开按钮"= 话音结束
    // demo=true：这是自检/演示数据，报表不计入达标比例，避免污染真实统计。
    addSpan("speech_end", "browser", 0, { marker: true, backend: "mock", source: "autotest", demo: true }, 0, runId);

    var asr0 = now();
    var asr = await postJson("/api/asr", { format: "wav", sample_rate: 16000, language: "zh" });
    var asr1 = now();
    var asrText = "";
    try {
      asrText = JSON.parse(asr.text).text || "";
    } catch (e) {
      R.errors.push("autotest ASR 解析失败");
    }
    addSpan("asr", "browser", asr1 - asr0, { side: "client", backend: "mock", demo: true }, asr0 - t0, runId);

    var chat0 = now();
    var chatResp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Run-Id": runId },
      body: JSON.stringify({ prompt: asrText || "这一页讲了什么" }),
    });
    var chat = await chatResp.json();
    var chat1 = now();
    addSpan("llm", "browser", chat1 - chat0, {
      side: "client",
      backend: "mock",
      provider: chat.provider || "-",
      degraded: !!chat.degraded,
      demo: true,
    }, chat0 - t0, runId);

    var tts0 = now();
    var ttsResp = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Run-Id": runId },
      body: JSON.stringify({ text: chat.text || "小兔子把大萝卜分给了森林里的朋友。" }),
    });
    var tHeader = now();
    addSpan("tts_first_byte", "browser", tHeader - tts0, { side: "client", backend: "mock", demo: true }, tts0 - t0, runId);
    var ab = await ttsResp.arrayBuffer();
    var tBody = now();
    addSpan("tts_done", "browser", tBody - tts0, { side: "client", backend: "mock", demo: true }, tts0 - t0, runId);

    var ctx = new (window.AudioContext || window.webkitAudioContext)();
    var audioBuf = await ctx.decodeAudioData(ab);
    var src = ctx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(ctx.destination);
    var tStart = now();
    var hasOut = typeof ctx.outputLatency === "number" && isFinite(ctx.outputLatency);
    var outMs = hasOut ? ctx.outputLatency * 1000 : ctx.baseLatency ? ctx.baseLatency * 1000 : 0;
    src.start();
    var firstAudio = tStart + outMs;
    addSpan("playback", "browser", firstAudio - tts0, {
      side: "client",
      backend: "mock",
      first_audio_at_ms: firstAudio - t0,
      estimated: !hasOut,
      demo: true,
    }, tts0 - t0, runId);
    try {
      src.onended = function () { /* 让浏览器自行释放 */ };
    } catch (e) {
      /* 忽略 */
    }

    var voiceMs = firstAudio - t0;
    record("语音链路（话音结束→首音）", voiceMs, "ms", "本地 mock 后端自检数据，不计入达标比例");
    R.chain = {
      runId: runId,
      voiceMs: round(voiceMs),
      degraded: !!chat.degraded,
      provider: chat.provider || null,
      estimatedOutputLatency: !hasOut,
    };
  }

  async function testHealth() {
    var r = await timed(function () {
      return fetch("/health").then(function (x) {
        return x.json();
      });
    });
    record("健康检查往返", r.ms);
    R.health = { ok: !!(r.value && r.value.ok), version: r.value && r.value.version };
  }

  async function testTts() {
    var t0 = now();
    var resp = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "小兔子把大萝卜分给了森林里的朋友。", voice_id: "xiaomei" }),
    });
    var tHeader = now();
    var firstByteHeader = parseFloat(resp.headers.get("X-TTS-First-Byte-Ms") || "0");
    var ab = await resp.arrayBuffer();
    var tBody = now();
    var ctx = new (window.AudioContext || window.webkitAudioContext)();
    var audioBuf = await ctx.decodeAudioData(ab);
    var tDecode = now();
    var played = false;
    try {
      var src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(ctx.destination);
      src.start();
      played = true;
    } catch (e) {
      R.errors.push("播放启动失败：" + e.message);
    }
    record("TTS 首包（响应头）", firstByteHeader);
    record("TTS 请求到响应头", tHeader - t0);
    record("TTS 请求到收完", tBody - t0);
    record("音频解码", tDecode - tBody);
    record("音频时长", audioBuf.duration * 1000, "ms", played ? "已尝试播放" : "未播放");
    R.audio = {
      sampleRate: audioBuf.sampleRate,
      durationMs: round(audioBuf.duration * 1000),
      decoded: true,
      playbackStarted: played,
    };
    addSpan("tts_first_byte", "server", firstByteHeader, { mock: true });
    addSpan("playback", "browser", tHeader - t0, { note: "autotest" });
  }

  async function testTouch() {
    var points = [
      { x: 300, y: 500, label: "小兔子" },
      { x: 690, y: 650, label: "大萝卜" },
      { x: 990, y: 150, label: "太阳" },
      { x: 1150, y: 880, label: "空白" },
    ];
    var viewport = { w: 1240, h: 930, dpr: window.devicePixelRatio || 1 };
    var image = { w: 1240, h: 930 };
    var hitTotal = 0;
    var times = [];
    for (var i = 0; i < points.length; i++) {
      var p = points[i];
      var r = await postJson("/api/touch-detect", {
        x: p.x,
        y: p.y,
        viewport: viewport,
        image_size: image,
      });
      times.push(r.ms);
      try {
        var data = JSON.parse(r.text);
        if (data.hit) hitTotal++;
        p.hit = data.hit ? data.hit.label : "未命中";
        p.expected = p.label;
      } catch (e) {
        R.errors.push("触控响应解析失败：" + e.message);
      }
    }
    var avg = times.reduce(function (a, b) {
      return a + b;
    }, 0) / times.length;
    record("触控识别往返（平均）", avg);
    record("触控命中数", hitTotal, "个", "4 个测试点中命中");
    R.touch = { points: points, avgMs: round(avg) };
    addSpan("retrieve", "server", avg, { mock_touch: true });
  }

  async function testPointerToPaint() {
    var box = document.createElement("div");
    box.style.cssText = "position:fixed;left:40px;top:40px;width:200px;height:120px;background:#dbeafe;";
    document.body.appendChild(box);
    var result = await new Promise(function (resolve) {
      var t0 = now();
      box.addEventListener(
        "pointerdown",
        function () {
          requestAnimationFrame(function () {
            resolve({ dispatchToFrame: now() - t0 });
          });
        },
        { once: true }
      );
      var ev = new PointerEvent("pointerdown", {
        bubbles: true,
        cancelable: true,
        clientX: 100,
        clientY: 80,
        pointerId: 1,
        pointerType: "touch",
        isPrimary: true,
      });
      box.dispatchEvent(ev);
      setTimeout(function () {
        resolve({ dispatchToFrame: null, timeout: true });
      }, 1000);
    });
    box.remove();
    if (result.timeout) {
      record("指针→画面反馈", null, "ms", "事件未触发");
      R.errors.push("pointerdown 事件未触发");
    } else {
      record("指针→画面反馈", result.dispatchToFrame);
      addSpan("render", "browser", result.dispatchToFrame, { stage: "pointer_to_paint" });
    }
    R.pointer = result;
  }

  async function testFrames() {
    var deltas = [];
    var last = now();
    var t0 = last;
    await new Promise(function (resolve) {
      function step() {
        var t = now();
        deltas.push(t - last);
        last = t;
        if (t - t0 < 1200) requestAnimationFrame(step);
        else resolve();
      }
      requestAnimationFrame(step);
    });
    deltas.shift();
    var sorted = deltas.slice().sort(function (a, b) {
      return a - b;
    });
    function pick(q) {
      if (!sorted.length) return null;
      return sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * q) - 1)];
    }
    var p95 = pick(0.95);
    var dropped = deltas.filter(function (d) {
      return d > 33.4;
    }).length;
    record("帧间隔 p95", p95);
    record("掉帧率", deltas.length ? (dropped / deltas.length) * 100 : null, "%");
    R.frames = { samples: deltas.length, p50: round(pick(0.5)), p95: round(p95), dropRate: round(deltas.length ? (dropped / deltas.length) * 100 : 0) };
  }

  async function testMic() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      record("麦克风起音（模拟设备）", null, "ms", "当前环境无麦克风 API");
      return;
    }
    try {
      var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      var ctx = new (window.AudioContext || window.webkitAudioContext)();
      var src = ctx.createMediaStreamSource(stream);
      var analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      src.connect(analyser);
      var buf = new Float32Array(analyser.fftSize);
      var t0 = now();
      var onset = null;
      var peak = 0;
      await new Promise(function (resolve) {
        var deadline = t0 + 3000;
        function tick() {
          analyser.getFloatTimeDomainData(buf);
          var sum = 0;
          for (var i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
          var rms = Math.sqrt(sum / buf.length);
          if (rms > peak) peak = rms;
          if (onset === null && rms > 0.01) onset = now() - t0;
          if (onset !== null || now() > deadline) {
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
      record("麦克风起音（模拟设备）", onset, "ms", "浏览器模拟音频，仅验证链路");
      record("麦克风峰值 RMS", peak, "rms");
      R.mic = { sampleRate: ctx.sampleRate, onsetMs: round(onset), peakRms: round(peak, 4) };
      if (onset !== null) addSpan("capture", "browser", onset, { simulated: true });
    } catch (e) {
      record("麦克风起音（模拟设备）", null, "ms", "不可用：" + e.message);
      R.errors.push("麦克风不可用：" + e.message);
    }
  }

  async function reportSpans() {
    if (!R.spans.length) return;
    var r = await postJson("/api/spans", { spans: R.spans });
    R.spanReport = { status: r.status, body: r.text.slice(0, 200) };
  }

  async function main() {
    R.env = {
      ua: navigator.userAgent,
      dpr: window.devicePixelRatio || 1,
      screen: screen.width + "x" + screen.height,
      viewport: window.innerWidth + "x" + window.innerHeight,
      touchPoints: navigator.maxTouchPoints || 0,
      secureContext: !!window.isSecureContext,
      time: new Date().toISOString(),
    };

    var steps = [testHealth, testVoiceChain, testTts, testTouch, testPointerToPaint, testFrames, testMic, reportSpans];
    for (var i = 0; i < steps.length; i++) {
      try {
        await steps[i]();
      } catch (e) {
        R.errors.push(steps[i].name + " 失败：" + e.message);
      }
    }

    document.getElementById("out").textContent = JSON.stringify(R, null, 2);
    document.documentElement.dataset.autotestDone = "1";
    window.__autotest = R;
    try {
      await fetch("/api/autotest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(R),
      });
    } catch (e) {
      R.errors.push("结果上报失败：" + e.message);
    }
  }

  main();
})();
