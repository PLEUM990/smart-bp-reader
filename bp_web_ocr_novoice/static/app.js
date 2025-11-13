(() => {
  const fileInput = document.getElementById('fileInput');
  const preview = document.getElementById('preview');
  const video = document.getElementById('video');
  const canvas = document.getElementById('canvas');
  const btnStart = document.getElementById('btnStart');
  const btnStop = document.getElementById('btnStop');
  const btnCapture = document.getElementById('btnCapture');
  const statusEl = document.getElementById('status');
  const dbgImg = document.getElementById('debugImage');

  const detectionBox = document.getElementById('detection-results');
  const actionButtons = document.getElementById('action-buttons');
  const nameSection = document.getElementById('nameSection');
  const idSection = document.getElementById('idSection'); // Added patient ID section
  const nameInput = document.getElementById('patientName');
  const idInput = document.getElementById('patientID'); // patient ID field (can be <select>)
  const idFilter = document.getElementById('patientIDFilter'); // optional text filter for ID select

  const valSYS = document.getElementById('valSYS');
  const valDIA = document.getElementById('valDIA');
  const valPULSE = document.getElementById('valPULSE');
  const editSYS = document.getElementById('editSYS');
  const editDIA = document.getElementById('editDIA');
  const editPULSE = document.getElementById('editPULSE');
  const btnSave = document.getElementById('btnSave');
  const btnCancel = document.getElementById('btnCancel');
  const idList = document.getElementById('idList');
  const nameList = document.getElementById('nameList');
  const interpEl = document.getElementById('bp-interpretation');

  let stream = null;
  let lastResult = null;
  let usersCache = [];

  // initial UI state
  detectionBox.hidden = true;
  nameSection.hidden = true;
  idSection.hidden = true; // Hide patient ID section initially
  actionButtons.hidden = true;
  btnSave.disabled = true;
  if (interpEl) interpEl.hidden = true;

  function setStatus(msg, isError = false) {
    statusEl.textContent = msg;
    statusEl.style.color = isError ? '#a30000' : '';
  }

  // ---------- ฟังก์ชันปรับสีตามค่าความดัน ----------
  function updateCardColor(sysVal, diaVal, pulseVal) {
    const sysBox = valSYS.closest('.kv');
    const diaBox = valDIA.closest('.kv');
    const pulseBox = valPULSE.closest('.kv');

    if (!sysBox || !diaBox || !pulseBox) return;

    const colorForSys = v => {
      if (!isFiniteNumber(v)) return 'neutral';
      if (v > 160) return 'danger';
      if (v > 140) return 'high';
      if (v >= 130) return 'mid';
      if (v >= 100) return 'good';
      if (v >= 90)  return 'adjust';
      return 'low';
    };
    const colorForDia = v => {
      if (!isFiniteNumber(v)) return 'neutral';
      if (v > 100) return 'danger';
      if (v >= 90) return 'high';
      if (v >= 70) return 'good';
      if (v >= 60) return 'adjust';
      return 'low';
    };
    const colorForPulse = v => {
      if (!isFiniteNumber(v)) return 'neutral';
      if (v > 100) return 'danger';
      if (v >= 60) return 'good';
      if (v > 0)   return 'low';
      return 'neutral';
    };

    sysBox.dataset.level = colorForSys(Number(sysVal));
    diaBox.dataset.level = colorForDia(Number(diaVal));
    pulseBox.dataset.level = colorForPulse(Number(pulseVal));
  }

  function isFiniteNumber(x) {
    const n = Number(x);
    return typeof n === 'number' && isFinite(n) && !Number.isNaN(n);
  }

  function showPreviewImage(blob) {
    preview.hidden = false;
    preview.src = URL.createObjectURL(blob);
  }

  // ---------- validation / save enable ----------
  function haveAllThreeValues() {
    const s = Number(editSYS.value);
    const d = Number(editDIA.value);
    const p = Number(editPULSE.value);
    const allFinite = isFiniteNumber(s) && isFiniteNumber(d) && isFiniteNumber(p);
    if (!allFinite) return false;
    return s > 1 && d > 1 && p > 1;
  }

  // exact identity requirement
  let exactIdentityOK = false;

  function haveValidIdentity() {
    const name = (nameInput.value || '').trim();
    const id = (idInput.value || '').trim();
    return name.length > 0 && id.length > 0 && exactIdentityOK === true;
  }

  async function verifyExactIdentity() {
    const name = nameInput.value.trim();
    const id = idInput.value.trim();
    if (!name || !id) { exactIdentityOK = false; updateSaveEnabled(); return; }
    try {
      const res = await fetch(`/api/user_by_id/${encodeURIComponent(id)}`);
      const data = await res.json();
      const ok = !!(data && data.ok && data.user && (data.user.full_name || '').trim() === name);
      exactIdentityOK = ok;
      if (!ok) {
        setStatus('ชื่อ–ID ไม่ตรงกับที่ลงทะเบียน กรุณาเลือกจากรายการให้ตรง', true);
      }
    } catch (e) {
      exactIdentityOK = false;
    } finally {
      updateSaveEnabled();
    }
  }

  function updateSaveEnabled() {
    // enable only if exact identity verified AND all three values are valid numbers
    btnSave.disabled = !(haveValidIdentity() && haveAllThreeValues());
  }

  // ---------- แปรผลค่าความดัน + คำแนะนำคร่าว ๆ ----------
  function interpretBP(sys, dia, pulse){
    let card = {
      title: '',   // แสดงอิโมจิ + ชื่อความเสี่ยง
      sub: '',     // แสดง Stage / เกณฑ์
      detail: '',  // คำอธิบายสั้น
      action: '',  // คำแนะนำ
      level: 'neutral'
    };

    // เกณฑ์วิกฤต ใช้ ≥180/110 ตามที่ขอ
    if (sys >= 180 || dia >= 110) {
      card.level = 'danger';
      card.title = '🔴 อันตราย (Critical)';
      card.sub = '≥180/110';
      card.detail = 'ปวดหัวรุนแรง เจ็บหน้าอก เหนื่อยผิดปกติ ตามัว';
      card.action = 'รีบส่ง รพ. ทันที (Emergency)';
    }
    // Stage 2
    else if (sys >= 140 || dia >= 90) {
      card.level = 'high';
      card.title = '🟠 สูง (High Risk)';
      card.sub = 'Stage 2';
      card.detail = 'มีความเสี่ยงร่วม เช่น เบาหวาน ไขมันสูง โรคไต โรคหัวใจ';
      card.action = 'ควรรับการรักษาโดยแพทย์และเฝ้าติดตามสม่ำเสมอ';
    }
    // Stage 1
    else if ((sys >= 130 && sys <= 139) || (dia >= 80 && dia <= 89)) {
      card.level = 'mid';
      card.title = '🟡 ปานกลาง (Moderate Risk)';
      card.sub = 'Stage 1';
      card.detail = 'อาจมีปัจจัยเสี่ยง 1–2 อย่าง (อายุ >60, อ้วน, สูบบุหรี่ ฯลฯ)';
      card.action = 'ปรับพฤติกรรม 1–3 เดือน ถ้ายังไม่ลด ควรปรึกษาแพทย์';
    }
    // Normal / Elevated -> Low risk
    else {
      card.level = 'good';
      card.title = '🟢 ต่ำ (Low Risk)';
      card.sub = 'Normal / Elevated';
      card.detail = 'ไม่มีโรคประจำตัว';
      card.action = 'คุมอาหาร ลดเค็ม ออกกำลังกาย ตรวจซ้ำปีละ 1 ครั้ง';
    }

    // แนบแปรผลชีพจรเพิ่มเติม
    let pulseNote = '';
    if (isFiniteNumber(pulse)) {
      if (pulse > 100) pulseNote = `ชีพจรเร็ว (${pulse}/นาที)`;
      else if (pulse < 50) pulseNote = `ชีพจรช้า (${pulse}/นาที)`;
      else pulseNote = `ชีพจรปกติ (${pulse}/นาที)`;
    }
    return { ...card, pulseNote };
  }

  function updateInterpretation(){
    if (!interpEl) return;
    const s = Number(editSYS.value);
    const d = Number(editDIA.value);
    const p = Number(editPULSE.value);
    if (!haveAllThreeValues()) { interpEl.hidden = true; interpEl.textContent = ''; return; }
    const r = interpretBP(s, d, p);
    interpEl.dataset.level = r.level;
    interpEl.hidden = false;
    interpEl.innerHTML = `
      <div class="risk-title">${r.title}</div>
      <div class="risk-sub">${r.sub}</div>
      <div class="risk-detail">${r.detail}</div>
      <div class="risk-action">${r.action}</div>
      <div class="risk-measured">วัดได้: SYS ${s} / DIA ${d}${isFiniteNumber(p) ? ` · ${r.pulseNote}` : ''}</div>
    `;
  }

  // ---------- Auto-fill name and ID ----------
  async function autoFillNameAndID() {
    const name = nameInput.value.trim();
    const id = idInput.value.trim();
    
    // If name is entered and ID is empty, try to get ID from database
    if (name && !id) {
      try {
        const response = await fetch(`/api/user_by_name/${encodeURIComponent(name)}`);
        const data = await response.json();
        if (data.ok && data.user) {
          idInput.value = data.user.user_id;
          updateSaveEnabled();
        }
      } catch (e) {
        console.error("Error fetching user ID:", e);
      }
    }
    // If ID is entered and name is empty, try to get name from database
    else if (id && !name) {
      try {
        const response = await fetch(`/api/user_by_id/${encodeURIComponent(id)}`);
        const data = await response.json();
        if (data.ok && data.user) {
          nameInput.value = data.user.full_name;
          updateSaveEnabled();
        }
      } catch (e) {
        console.error("Error fetching user name:", e);
      }
    }
  }

  // wire inputs to validation and auto-fill
  [editSYS, editDIA, editPULSE].forEach(el => {
    el.addEventListener('input', () => {
      // keep displayed color in sync with edits
      updateCardColor(editSYS.value, editDIA.value, editPULSE.value);
      updateSaveEnabled();
      updateInterpretation();
    });
  });

  // Add auto-fill functionality to name and ID inputs
  nameInput.addEventListener('input', () => {
    exactIdentityOK = false; // typing invalidates previous verification until user leaves the field
    updateSaveEnabled();
  });

  idInput.addEventListener('input', () => {
    updateSaveEnabled();
    clearTimeout(idInput.autoFillTimeout);
    idInput.autoFillTimeout = setTimeout(async () => { await autoFillNameAndID(); await verifyExactIdentity(); }, 500);
  });

  // ---------- Populate choices for name (datalist) and ID (datalist or select) ----------
  async function loadUsersList(){
    try {
      const res = await fetch('/api/users');
      const data = await res.json();
      if (!data || !data.ok || !Array.isArray(data.users)) return;
      // name suggestions remain in datalist
      if (nameList) nameList.innerHTML = '';
      // ID field may be a <select> (formal) or an <input list> (legacy)
      const isSelectID = idInput && idInput.tagName === 'SELECT';
      if (isSelectID) {
        idInput.innerHTML = '';
        const ph = document.createElement('option');
        ph.value = '';
        ph.textContent = '— เลือกเลข ID —';
        idInput.appendChild(ph);
      } else if (idList) {
        idList.innerHTML = '';
      }
      for (const u of data.users){
        if (nameList){
          const optN = document.createElement('option');
          optN.value = u.full_name;
          optN.label = `${u.full_name} · ${u.user_id}`;
          nameList.appendChild(optN);
        }
        if (isSelectID) {
          const opt = document.createElement('option');
          opt.value = u.user_id;
          opt.textContent = `${u.user_id} · ${u.full_name}`;
          idInput.appendChild(opt);
        } else if (idList) {
          const optI = document.createElement('option');
          optI.value = u.user_id;
          optI.label = `${u.user_id} · ${u.full_name}`;
          idList.appendChild(optI);
        }
      }
    } catch (e) {
      console.warn('loadUsersList failed', e);
    }
  }

  // ---------- send to server ----------
  async function sendToServer(blob) {
    setStatus('กำลังประมวลผล การตรวจจับตัวเลข...');
    const fd = new FormData();
    fd.append('file', blob, 'capture.jpg');
    try {
      const res = await fetch('/api/upload', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'อัพโหลดไม่สำเร็จ');

      lastResult = data;
      const { values = {}, debug_png_b64 = null } = data;

      detectionBox.hidden = false;
      nameSection.hidden = false;
      idSection.hidden = false; // Show patient ID section
      actionButtons.hidden = false;

      // normalize text -> show placeholders
      const s = (values.SYS === undefined || values.SYS === null) ? '' : String(values.SYS);
      const d = (values.DIA === undefined || values.DIA === null) ? '' : String(values.DIA);
      const p = (values.PULSE === undefined || values.PULSE === null) ? '' : String(values.PULSE);

      valSYS.textContent = s || '--';
      valDIA.textContent = d || '--';
      valPULSE.textContent = p || '--';

      editSYS.value = s || '';
      editDIA.value = d || '';
      editPULSE.value = p || '';

      if (debug_png_b64) {
        dbgImg.src = `data:image/png;base64,${debug_png_b64}`;
        dbgImg.hidden = false;
      } else {
        dbgImg.hidden = true;
      }

      // update color based on whatever values we have (or neutral)
      updateCardColor(editSYS.value, editDIA.value, editPULSE.value);
      updateInterpretation();

      // require all three values: if not complete, alert and keep Save disabled
      const ok3 = haveAllThreeValues();
      if (!ok3) {
        setStatus('อ่านค่าไม่ครบหรือไม่ถูกต้อง (ต้อง > 1) กรุณากรอก SYS/DIA/PULSE ให้ครบก่อนบันทึก', true);
      } else {
        setStatus('ตรวจจับสำเร็จ โปรดตรวจสอบและใส่ชื่อและเลข ID ให้ตรงกับทะเบียนเพื่อบันทึก');
      }
      // ensure Save button state reflects current values + name/ID
      updateSaveEnabled();

      // decide if can save
      if (!haveAllThreeValues()) {
        setStatus('ผลการตรวจจับตัวเลขขาดบางค่า — กรุณากรอกหรือแก้ไขค่า SYS/DIA/PULSE ก่อนบันทึก', true);
      } else if (!haveValidIdentity()) {
        setStatus('ผลการตรวจจับพร้อม — กรุณากรอกชื่อและเลข ID ให้ตรงกับทะเบียนก่อนบันทึก');
      } else {
        setStatus('ผลการตรวจจับตัวเลขพร้อม — กด "บันทึก" เพื่อบันทึกข้อมูล');
      }
      updateSaveEnabled();

    } catch (e) {
      console.error(e);
      setStatus('ผิดพลาด: ' + (e.message || e));
      // keep detection area visible so user can try again or edit
      detectionBox.hidden = false;
      nameSection.hidden = false;
      idSection.hidden = false; // Show patient ID section
      actionButtons.hidden = false;
      updateSaveEnabled();
    }
  }

  // ---------- เปิด/ปิดกล้อง ----------
  btnStart.addEventListener('click', async () => {
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
      video.srcObject = stream;
      setStatus('เปิดกล้องแล้ว');
      btnStart.disabled = true;
      btnStop.disabled = false;
      btnCapture.disabled = false;
    } catch (e) {
      setStatus('ไม่สามารถเปิดกล้อง: ' + e.message);
    }
  });

  btnStop.addEventListener('click', () => {
    if (stream) {
      stream.getTracks().forEach(t => t.stop());
      stream = null;
    }
    video.srcObject = null;
    btnStart.disabled = false;
    btnStop.disabled = true;
    btnCapture.disabled = true;
    setStatus('ปิดกล้องแล้ว');
  });

  // ---------- แคปภาพ ----------
  btnCapture.addEventListener('click', async () => {
    if (!stream) {
      setStatus('ยังไม่เปิดกล้อง เลือกไฟล์ได้เช่นกัน');
      return;
    }
    const v = video;
    const w = v.videoWidth || 640;
    const h = v.videoHeight || 480;
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(v, 0, 0, w, h);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.92));
    showPreviewImage(blob);
    await sendToServer(blob);
  });

  // ---------- อัพโหลดไฟล์ ----------
  fileInput.addEventListener('change', async (e) => {
    if (!e.target.files || !e.target.files[0]) return;
    const f = e.target.files[0];
    preview.hidden = false;
    preview.src = URL.createObjectURL(f);
    await sendToServer(f);
    fileInput.value = '';
  });

  // ---------- บันทึก ----------
  btnSave.addEventListener('click', async () => {
    // Double-check validation before sending
    if (!haveValidIdentity()) {
      setStatus('กรุณากรอกชื่อและเลข ID ให้ตรงกับทะเบียนก่อนบันทึก', true);
      return;
    }
    if (!haveAllThreeValues()) {
      setStatus('กรุณากรอกค่าทั้ง 3 ค่า (SYS/DIA/PULSE) ให้ถูกต้องและมากกว่า 1 ก่อนบันทึก', true);
      return;
    }

    const payload = {
      name: nameInput.value.trim(),
      patient_id: idInput.value.trim(), // Added patient ID to payload
      SYS: Number(editSYS.value),
      DIA: Number(editDIA.value),
      PULSE: Number(editPULSE.value),
      meta: lastResult?.meta || {},
      debug_png_b64: lastResult?.debug_png_b64 || null
    };

    try {
      setStatus('กำลังบันทึก...');
      btnSave.disabled = true;
      const res = await fetch('/api/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'บันทึกไม่สำเร็จ');
      setStatus('บันทึกข้อมูลแล้ว → ' + (data.path || 'สำเร็จ'));
      // optional: redirect to history for this name or ID
      const searchParam = payload.name || payload.patient_id;
      if (searchParam) {
        const go = confirm('เปิดดูประวัติของ "' + searchParam + '" ตอนนี้เลยไหม?');
        if (go) location.href = '/history?name=' + encodeURIComponent(searchParam);
      }
    } catch (e) {
      console.error(e);
      setStatus('ผิดพลาดขณะบันทึก: ' + (e.message || e), true);
      btnSave.disabled = false;
    }
  });

  btnCancel.addEventListener('click', () => {
    detectionBox.hidden = true;
    nameSection.hidden = true;
    idSection.hidden = true; // Hide patient ID section
    actionButtons.hidden = true;
    // clear values & preview
    valSYS.textContent = '--';
    valDIA.textContent = '--';
    valPULSE.textContent = '--';
    editSYS.value = ''; editDIA.value = ''; editPULSE.value = '';
    nameInput.value = '';
    idInput.value = ''; // Clear patient ID input
    preview.hidden = true;
    dbgImg.hidden = true;
    setStatus('ยกเลิกผลลัพธ์ล่าสุด');
    btnSave.disabled = true;
    if (interpEl) { interpEl.hidden = true; interpEl.textContent = ''; }
  });

  // update color when user edits manually (already added)
  [editSYS, editDIA, editPULSE].forEach(inp => {
    inp.addEventListener('input', () => {
      updateCardColor(editSYS.value, editDIA.value, editPULSE.value);
      updateSaveEnabled();
      updateInterpretation();
    });
  });

  // also update save enable when name or ID changes
  [nameInput, idInput].forEach(input => {
    input.addEventListener('input', () => updateSaveEnabled());
  });

  // Trigger auto-fill immediately when user chooses from datalist (change event)
  nameInput.addEventListener('change', async () => { await autoFillNameAndID(); await verifyExactIdentity(); });
  idInput.addEventListener('change', async () => { await autoFillNameAndID(); await verifyExactIdentity(); });

  // Load user lists for datalists on startup
  loadUsersList();

})();
