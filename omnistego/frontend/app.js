(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const state = {
    encodeCarrierKind: "file", // "file" | "text"
    encodePayloadKind: "text", // "text" | "file"
    encodeCarrierFile: null,
    encodeDetectedType: null, // "image" | "audio" | "video"
    encodeCapacityBytes: null,
    encodePreviewObjectUrl: null,

    decodeCarrierKind: "file",
    decodeStegoFile: null,
    decodeDetectedType: null,
  };

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined) return "—";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function detectClientType(filename) {
    const ext = (filename.split(".").pop() || "").toLowerCase();
    if (["png", "bmp", "jpg", "jpeg", "webp", "tiff", "tif"].includes(ext)) return "image";
    if (["wav", "flac"].includes(ext)) return "audio";
    if (["mp4", "avi", "mkv"].includes(ext)) return "video";
    return null;
  }

  function showError(elId, msg) {
    const el = $(elId);
    if (!msg) {
      el.classList.add("hidden");
      el.textContent = "";
    } else {
      el.textContent = msg;
      el.classList.remove("hidden");
    }
  }

  // Primary Tabs (Encode / Decode)
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-selected", b === btn ? "true" : "false");
      });
      $("panel-encode").classList.toggle("hidden", target !== "encode");
      $("panel-decode").classList.toggle("hidden", target !== "decode");
    });
  });

  // Toggle password visibility
  document.querySelectorAll(".toggle-pw").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = $(btn.dataset.target);
      input.type = input.type === "password" ? "text" : "password";
    });
  });

  // Encode Carrier Kind Switch (File vs Text)
  $("encode-carrier-kind").querySelectorAll(".pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.encodeCarrierKind = pill.dataset.kind;
      $("encode-carrier-kind").querySelectorAll(".pill").forEach((p) => p.classList.toggle("active", p === pill));
      const isText = state.encodeCarrierKind === "text";
      $("encode-file-carrier-box").classList.toggle("hidden", isText);
      $("encode-text-carrier-box").classList.toggle("hidden", !isText);
      if (isText) {
        $("encode-options-image").classList.add("hidden");
        $("encode-options-audio").classList.add("hidden");
        $("encode-options-video").classList.add("hidden");
        refreshCapacity();
      } else {
        updateEncodeOptionsVisibility();
        refreshCapacity();
      }
    });
  });

  // Encode Payload Kind Switch (Text vs File)
  $("encode-payload-kind").querySelectorAll(".pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.encodePayloadKind = pill.dataset.payload;
      $("encode-payload-kind").querySelectorAll(".pill").forEach((p) => p.classList.toggle("active", p === pill));
      $("payload-text-box").classList.toggle("hidden", state.encodePayloadKind !== "text");
      $("payload-file-box").classList.toggle("hidden", state.encodePayloadKind !== "file");
      updateCapacityMeter();
    });
  });

  function updateEncodeOptionsVisibility() {
    const t = state.encodeDetectedType;
    $("encode-options-image").classList.toggle("hidden", t !== "image");
    $("encode-options-audio").classList.toggle("hidden", t !== "audio");
    $("encode-options-video").classList.toggle("hidden", t !== "video");
  }

  function currentEncodeLsbBits() {
    if (state.encodeDetectedType === "image") return parseInt($("img-lsb-bits").value, 10);
    if (state.encodeDetectedType === "audio") return parseInt($("audio-lsb-bits").value, 10);
    if (state.encodeDetectedType === "video") return parseInt($("video-lsb-bits").value, 10);
    return 1;
  }

  function getPayloadByteSize() {
    if (state.encodePayloadKind === "file") {
      const f = $("secret-file-input").files[0];
      return f ? f.size + (f.name ? new TextEncoder().encode(f.name).length : 0) : 0;
    }
    return new TextEncoder().encode($("secret-text").value || "").length;
  }

  function updateCapacityMeter() {
    const maxBytes = state.encodeCapacityBytes;
    const usedBytes = getPayloadByteSize();
    const bar = $("capacity-bar");
    const nums = $("capacity-numbers");
    const hint = $("capacity-hint");

    if (maxBytes === null) {
      nums.textContent = `${formatBytes(usedBytes)} / —`;
      bar.style.width = "0%";
      bar.className = "progress-fill";
      hint.textContent = "Pilih media carrier untuk menghitung kapasitas maksimal.";
      return;
    }

    const pct = maxBytes > 0 ? Math.min(100, (usedBytes / maxBytes) * 100) : 100;
    nums.textContent = `${formatBytes(usedBytes)} / ${formatBytes(maxBytes)} (${pct.toFixed(1)}%)`;
    bar.style.width = `${pct}%`;
    bar.className = "progress-fill";

    if (usedBytes > maxBytes) {
      bar.classList.add("danger");
      hint.textContent = "Payload melebihi kapasitas media! Kurangi ukuran payload atau gunakan 2-bit LSB.";
    } else if (pct > 80) {
      bar.classList.add("warn");
      hint.textContent = "Kapasitas mendekati batas maksimal.";
    } else {
      hint.textContent = "Kapasitas aman untuk penyisipan.";
    }
  }

  async function refreshCapacity() {
    if (state.encodeCarrierKind === "text") {
      const coverText = $("encode-cover-text").value || "";
      const fd = new FormData();
      fd.append("media_type", "text");
      fd.append("cover_text", coverText);
      try {
        const res = await fetch("/api/capacity", { method: "POST", body: fd });
        if (res.ok) {
          const data = await res.json();
          state.encodeCapacityBytes = data.usable_capacity_bytes;
          updateCapacityMeter();
        }
      } catch (_) {}
      return;
    }

    if (!state.encodeCarrierFile) {
      state.encodeCapacityBytes = null;
      updateCapacityMeter();
      return;
    }

    const fd = new FormData();
    fd.append("media_type", "auto");
    fd.append("lsb_bits", String(currentEncodeLsbBits()));
    fd.append("video_mode", $("video-mode").value);
    fd.append("file", state.encodeCarrierFile);

    try {
      const res = await fetch("/api/capacity", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        showError("encode-error", data.detail || "Gagal membaca kapasitas media.");
        return;
      }
      showError("encode-error", "");
      state.encodeDetectedType = data.media_type;
      state.encodeCapacityBytes = data.usable_capacity_bytes;
      $("encode-detected-type").textContent = data.media_type.toUpperCase();

      if (data.media_type === "image") {
        $("encode-carrier-specs").textContent = `${data.width}×${data.height} px · ${data.mode} · Maks ${formatBytes(data.usable_capacity_bytes)}`;
      } else if (data.media_type === "audio") {
        $("encode-carrier-specs").textContent = `${data.samplerate} Hz · ${data.channels}ch · ${data.subtype} · ${data.duration_seconds}s · Maks ${formatBytes(data.usable_capacity_bytes)}`;
      } else if (data.media_type === "video") {
        $("encode-carrier-specs").textContent = `${data.width}×${data.height} · ${data.frame_count} frames @ ${data.fps} fps · Maks ${formatBytes(data.usable_capacity_bytes)}`;
      }

      updateEncodeOptionsVisibility();
      updateCapacityMeter();
    } catch (err) {
      showError("encode-error", `Gagal menghubungi API: ${err.message}`);
    }
  }

  function handleEncodeCarrierFile(file) {
    if (!file) return;
    const detected = detectClientType(file.name);
    if (!detected) {
      showError("encode-error", `Format file '${file.name}' tidak didukung.`);
      return;
    }
    showError("encode-error", "");
    state.encodeCarrierFile = file;
    state.encodeDetectedType = detected;
    if (state.encodePreviewObjectUrl) URL.revokeObjectURL(state.encodePreviewObjectUrl);
    state.encodePreviewObjectUrl = URL.createObjectURL(file);

    $("encode-carrier-name").textContent = `${file.name} (${formatBytes(file.size)})`;
    $("encode-detected-type").textContent = detected.toUpperCase();
    $("encode-dropzone").classList.add("hidden");
    $("encode-carrier-meta").classList.remove("hidden");

    if (detected === "audio") {
      const ext = file.name.split(".").pop().toLowerCase();
      if (ext === "wav" || ext === "flac") $("audio-out-fmt").value = ext;
    }

    updateEncodeOptionsVisibility();
    refreshCapacity();
  }

  function setupDropzone(dropzoneId, inputId, browseBtnId, onFile) {
    const dz = $(dropzoneId);
    const inp = $(inputId);
    const btn = $(browseBtnId);

    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      inp.click();
    });
    dz.addEventListener("click", () => inp.click());
    inp.addEventListener("change", () => {
      if (inp.files[0]) onFile(inp.files[0]);
    });

    ["dragenter", "dragover"].forEach((ev) => {
      dz.addEventListener(ev, (e) => {
        e.preventDefault();
        dz.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      dz.addEventListener(ev, (e) => {
        e.preventDefault();
        dz.classList.remove("drag-over");
      });
    });
    dz.addEventListener("drop", (e) => {
      if (e.dataTransfer.files[0]) onFile(e.dataTransfer.files[0]);
    });
  }

  setupDropzone("encode-dropzone", "encode-carrier-input", "encode-browse-btn", handleEncodeCarrierFile);

  $("encode-clear-carrier").addEventListener("click", () => {
    state.encodeCarrierFile = null;
    state.encodeDetectedType = null;
    state.encodeCapacityBytes = null;
    $("encode-carrier-input").value = "";
    $("encode-carrier-meta").classList.add("hidden");
    $("encode-dropzone").classList.remove("hidden");
    updateEncodeOptionsVisibility();
    updateCapacityMeter();
  });

  $("img-lsb-bits").addEventListener("change", refreshCapacity);
  $("audio-lsb-bits").addEventListener("change", refreshCapacity);
  $("video-lsb-bits").addEventListener("change", refreshCapacity);
  $("video-mode").addEventListener("change", () => {
    const isMeta = $("video-mode").value === "metadata";
    $("video-fmt-wrap").classList.toggle("hidden", isMeta);
    $("video-lsb-wrap").classList.toggle("hidden", isMeta);
    refreshCapacity();
  });

  $("secret-text").addEventListener("input", updateCapacityMeter);
  $("encode-cover-text").addEventListener("input", () => {
    if (state.encodeCarrierKind === "text") refreshCapacity();
  });
  $("secret-file-input").addEventListener("change", () => {
    const f = $("secret-file-input").files[0];
    $("secret-file-info").textContent = f ? `${f.name} (${formatBytes(f.size)})` : "Belum ada file dipilih.";
    updateCapacityMeter();
  });

  function drawWaveform(canvas, points, color) {
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    if (!points || !points.length) return;

    ctx.fillStyle = color;
    const barW = Math.max(2, w / points.length - 1);
    const step = w / points.length;
    points.forEach((p, idx) => {
      const barH = Math.max(2, p * (h - 8));
      const x = idx * step;
      const y = (h - barH) / 2;
      ctx.fillRect(x, y, barW, barH);
    });
  }

  function renderMetrics(containerId, items) {
    const el = $(containerId);
    el.innerHTML = items
      .map(
        ([label, val]) => `
        <div class="metric-item">
          <div class="metric-label">${label}</div>
          <div class="metric-val">${val}</div>
        </div>`
      )
      .join("");
  }

  // Submit Encode
  $("encode-submit-btn").addEventListener("click", async () => {
    showError("encode-error", "");
    const password = $("encode-password").value;
    if (!password) {
      showError("encode-error", "Password enkripsi wajib diisi.");
      return;
    }

    const fd = new FormData();
    fd.append("password", password);
    fd.append("payload_mode", state.encodePayloadKind);

    if (state.encodePayloadKind === "file") {
      const sf = $("secret-file-input").files[0];
      if (!sf) {
        showError("encode-error", "Pilih file rahasia yang akan disisipkan.");
        return;
      }
      fd.append("secret_file", sf);
    } else {
      const st = $("secret-text").value;
      if (!st) {
        showError("encode-error", "Pesan rahasia tidak boleh kosong.");
        return;
      }
      fd.append("secret_text", st);
    }

    if (state.encodeCarrierKind === "text") {
      const ct = $("encode-cover-text").value;
      if (!ct.trim()) {
        showError("encode-error", "Teks sampul (cover text) wajib diisi.");
        return;
      }
      fd.append("media_type", "text");
      fd.append("cover_text", ct);
    } else {
      if (!state.encodeCarrierFile) {
        showError("encode-error", "Unggah file media carrier terlebih dahulu.");
        return;
      }
      fd.append("media_type", "auto");
      fd.append("carrier_file", state.encodeCarrierFile);

      if (state.encodeDetectedType === "image") {
        fd.append("lsb_bits", $("img-lsb-bits").value);
        fd.append("output_format", $("img-out-fmt").value);
        fd.append("randomized", String($("img-randomized").checked));
      } else if (state.encodeDetectedType === "audio") {
        fd.append("lsb_bits", $("audio-lsb-bits").value);
        fd.append("output_format", $("audio-out-fmt").value);
      } else if (state.encodeDetectedType === "video") {
        const vMode = $("video-mode").value;
        fd.append("video_mode", vMode);
        if (vMode === "frame_lsb") {
          const [vFmt, vCodec] = $("video-out-fmt").value.split(":");
          fd.append("output_format", vFmt);
          fd.append("video_codec", vCodec);
          fd.append("lsb_bits", $("video-lsb-bits").value);
        }
      }
    }

    const btn = $("encode-submit-btn");
    btn.disabled = true;
    btn.textContent = "Memproses enkripsi & penyisipan...";

    try {
      const res = await fetch("/api/encode", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        showError("encode-error", data.detail || "Gagal melakukan encode.");
        return;
      }

      $("encode-result").classList.remove("hidden");
      $("encode-elapsed-badge").textContent = `${data.elapsed_ms} ms`;

      if (data.media_type === "text") {
        $("encode-result-text-wrap").classList.remove("hidden");
        $("encode-result-media-wrap").classList.add("hidden");
        $("encode-result-text").value = data.stego_text;
        renderMetrics("encode-metrics", [
          ["Media", "Unicode ZWC"],
          ["Karakter Tersembunyi", `${data.zwc_count} ZWC`],
          ["Ukuran Frame", formatBytes(data.frame_bytes)],
          ["Payload SHA-256", `${data.payload_sha256.slice(0, 16)}…`],
        ]);
      } else {
        $("encode-result-text-wrap").classList.add("hidden");
        $("encode-result-media-wrap").classList.remove("hidden");
        $("encode-download-btn").href = data.download_url;
        $("encode-download-btn").setAttribute("download", data.filename);

        const metrics = [
          ["Media", `${data.media_type.toUpperCase()} (${data.output_format.toUpperCase()})`],
          ["PSNR / SNR", data.psnr_db === null ? "∞ (Identik)" : `${data.psnr_db} dB`],
          ["Frame Terenkripsi", formatBytes(data.frame_bytes)],
          ["Payload SHA-256", `${data.payload_sha256.slice(0, 16)}…`],
        ];
        if (data.mse !== undefined) metrics.push(["MSE", String(data.mse)]);
        renderMetrics("encode-metrics", metrics);

        const cmp = $("encode-compare-grid");
        cmp.innerHTML = "";
        if (data.media_type === "image") {
          cmp.innerHTML = `
            <div class="compare-pane">
              <h4>Before (Original)</h4>
              <img src="${state.encodePreviewObjectUrl}" alt="Original image" />
            </div>
            <div class="compare-pane">
              <h4>After (Stego ${data.output_format.toUpperCase()})</h4>
              <img src="${data.preview_url}" alt="Stego image" />
            </div>`;
        } else if (data.media_type === "audio") {
          cmp.innerHTML = `
            <div class="compare-pane">
              <h4>Before Waveform (Original)</h4>
              <canvas class="waveform" id="wf-before" width="420" height="70"></canvas>
              <audio controls src="${state.encodePreviewObjectUrl}"></audio>
            </div>
            <div class="compare-pane">
              <h4>After Waveform (Stego ${data.output_format.toUpperCase()})</h4>
              <canvas class="waveform" id="wf-after" width="420" height="70"></canvas>
              <audio controls src="${data.preview_url}"></audio>
            </div>`;
          drawWaveform($("wf-before"), data.waveform_before, "#38bdf8");
          drawWaveform($("wf-after"), data.waveform_after, "#10b981");
        } else if (data.media_type === "video") {
          cmp.innerHTML = `
            <div class="compare-pane">
              <h4>Original Video</h4>
              <video controls src="${state.encodePreviewObjectUrl}"></video>
            </div>
            <div class="compare-pane">
              <h4>Stego Output (${data.mode})</h4>
              <p class="muted small">File <strong>${data.filename}</strong> siap diunduh.</p>
              ${data.output_format === "mp4" ? `<video controls src="${data.preview_url}"></video>` : `<p class="muted small">Container lossless ${data.output_format.toUpperCase()} (${data.codec || "lossless"}) mempertahankan bit secara eksak.</p>`}
            </div>`;
        }
      }
    } catch (err) {
      showError("encode-error", `Gagal memproses request: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Enkripsi & Sisipkan Pesan";
    }
  });

  // Copy buttons
  $("copy-stego-text-btn").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("encode-result-text").value);
    $("copy-stego-text-btn").textContent = "✓ Tersalin!";
    setTimeout(() => ($("copy-stego-text-btn").textContent = "Salin Stego-Text"), 1600);
  });

  $("copy-decoded-text-btn").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("decode-result-text").value);
    $("copy-decoded-text-btn").textContent = "✓ Tersalin!";
    setTimeout(() => ($("copy-decoded-text-btn").textContent = "Salin Pesan"), 1600);
  });

  // DECODE LOGIC
  $("decode-carrier-kind").querySelectorAll(".pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.decodeCarrierKind = pill.dataset.kind;
      $("decode-carrier-kind").querySelectorAll(".pill").forEach((p) => p.classList.toggle("active", p === pill));
      const isText = state.decodeCarrierKind === "text";
      $("decode-file-carrier-box").classList.toggle("hidden", isText);
      $("decode-text-carrier-box").classList.toggle("hidden", !isText);
      if (isText) $("decode-options-lsb").classList.add("hidden");
      else updateDecodeOptions();
    });
  });

  function updateDecodeOptions() {
    const t = state.decodeDetectedType;
    if (!t || state.decodeCarrierKind === "text") {
      $("decode-options-lsb").classList.add("hidden");
      return;
    }
    $("decode-options-lsb").classList.remove("hidden");
    $("decode-img-random-wrap").classList.toggle("hidden", t !== "image");
    $("decode-video-mode-wrap").classList.toggle("hidden", t !== "video");
  }

  function handleDecodeStegoFile(file) {
    if (!file) return;
    const detected = detectClientType(file.name);
    if (!detected) {
      showError("decode-error", `Format file '${file.name}' tidak didukung.`);
      return;
    }
    showError("decode-error", "");
    state.decodeStegoFile = file;
    state.decodeDetectedType = detected;
    $("decode-carrier-name").textContent = `${file.name} (${formatBytes(file.size)})`;
    $("decode-detected-type").textContent = detected.toUpperCase();
    $("decode-dropzone").classList.add("hidden");
    $("decode-carrier-meta").classList.remove("hidden");
    updateDecodeOptions();
  }

  setupDropzone("decode-dropzone", "decode-stego-input", "decode-browse-btn", handleDecodeStegoFile);

  $("decode-clear-carrier").addEventListener("click", () => {
    state.decodeStegoFile = null;
    state.decodeDetectedType = null;
    $("decode-stego-input").value = "";
    $("decode-carrier-meta").classList.add("hidden");
    $("decode-dropzone").classList.remove("hidden");
    updateDecodeOptions();
  });

  $("decode-submit-btn").addEventListener("click", async () => {
    showError("decode-error", "");
    const password = $("decode-password").value;
    if (!password) {
      showError("decode-error", "Password dekripsi wajib diisi.");
      return;
    }

    const fd = new FormData();
    fd.append("password", password);

    if (state.decodeCarrierKind === "text") {
      const st = $("decode-stego-text").value;
      if (!st) {
        showError("decode-error", "Tempel teks stego terlebih dahulu.");
        return;
      }
      fd.append("media_type", "text");
      fd.append("stego_text", st);
    } else {
      if (!state.decodeStegoFile) {
        showError("decode-error", "Unggah file stego terlebih dahulu.");
        return;
      }
      fd.append("media_type", "auto");
      fd.append("stego_file", state.decodeStegoFile);
      fd.append("lsb_bits", $("decode-lsb-bits").value);
      fd.append("randomized", String($("decode-img-randomized").checked));
      fd.append("video_mode", $("decode-video-mode").value);
    }

    const btn = $("decode-submit-btn");
    btn.disabled = true;
    btn.textContent = "Mengekstrak & mendekripsi...";

    try {
      const res = await fetch("/api/decode", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        $("decode-result").classList.add("hidden");
        showError("decode-error", data.detail || "Gagal mendekode media.");
        return;
      }

      $("decode-result").classList.remove("hidden");
      $("decode-elapsed-badge").textContent = `${data.elapsed_ms} ms`;

      renderMetrics("decode-metrics", [
        ["Media Sumber", data.media_type.toUpperCase()],
        ["Tipe Payload", data.payload_type === "file" ? `File (${data.filename})` : "Teks UTF-8"],
        ["Ukuran Asli", formatBytes(data.size_bytes)],
        ["SHA-256 Asli", `${data.sha256.slice(0, 16)}…`],
      ]);

      if (data.payload_type === "file") {
        $("decode-result-text-wrap").classList.add("hidden");
        $("decode-result-file-wrap").classList.remove("hidden");
        $("decode-download-btn").href = data.download_url;
        $("decode-download-btn").setAttribute("download", data.filename || "extracted.bin");
        $("decode-download-btn").textContent = `⬇ Unduh ${data.filename || "File Rahasia"}`;
      } else {
        $("decode-result-text-wrap").classList.remove("hidden");
        $("decode-result-file-wrap").classList.add("hidden");
        $("decode-result-text").value = data.text;
      }
    } catch (err) {
      showError("decode-error", `Gagal memproses request: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Ekstrak & Dekripsi Pesan";
    }
  });
})();

