const state = {
  families: [],
  bookingGroups: [],
  stats: null,
  filter: "all",
  expandedFamilies: new Set(),
  directUploadGuestId: null,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatWhatsAppUrl(mobile, guestName, familyName) {
  let digits = String(mobile || "").replace(/\D/g, "");
  if (digits.length === 10) digits = "91" + digits;
  if (digits.length < 10) return null;
  const text = encodeURIComponent(
    `જય સ્વામિનારાયણ 🙏\n\nવૃંદાવન યાત્રા (૮ માર્ચ ૨૦૨૭ — ભાણીના લગ્ન) માટે ટ્રેન બુકિંગ અને મુસાફરીની તૈયારી ચાલી રહી છે.\n\nકૃપા કરીને ${guestName} (${familyName}) નું આધાર કાર્ડ (ફોટો અથવા PDF) વહેલી તકે મોકલશો.\n\n(જો તમે પહેલાથી જ આધાર કાર્ડ અને ટ્રાવેલ ડિટેલ્સ મોકલી દીધી હોય, તો કૃપા કરીને આ મેસેજને અવગણશો.)\nઆભાર!`
  );
  return `https://wa.me/${digits}?text=${text}`;
}

function formatTicketWhatsAppUrl(mobile, guestName, familyName, tt) {
  let digits = String(mobile || "").replace(/\D/g, "");
  if (digits.length === 10) digits = "91" + digits;
  if (digits.length < 10 || !tt) return null;
  let msg = `જય સ્વામિનારાયણ 🙏\n\n🚆 *વૃંદાવન યાત્રા ટ્રેન ટિકિટ*\nમુસાફર: *${guestName}* (${familyName})\n`;
  if (tt.train_number || tt.train_name) msg += `ટ્રેન: *${tt.train_number} ${tt.train_name}*\n`;
  if (tt.travel_date || tt.departure_time) msg += `તારીખ અને સમય: ${tt.travel_date} ${tt.departure_time}\n`;
  if (tt.departure_station || tt.arrival_station) msg += `રૂટ: ${tt.departure_station} → ${tt.arrival_station}\n`;
  if (tt.coach_number || tt.seat_number) msg += `કોચ / સીટ: *${tt.coach_number} / ${tt.seat_number}* (${tt.berth_type || ""})\n`;
  if (tt.pnr) msg += `PNR: ${tt.pnr}\n`;
  if (tt.return_train_number || tt.return_coach || tt.return_seat) {
    msg += `\n🔁 *પરત મુસાફરી (Return Journey)*\n`;
    if (tt.return_train_number || tt.return_train_name) msg += `ટ્રેન: *${tt.return_train_number} ${tt.return_train_name}*\n`;
    if (tt.return_date || tt.return_time) msg += `તારીખ અને સમય: ${tt.return_date} ${tt.return_time}\n`;
    if (tt.return_from || tt.return_to) msg += `રૂટ: ${tt.return_from} → ${tt.return_to}\n`;
    if (tt.return_coach || tt.return_seat) msg += `કોચ / સીટ: *${tt.return_coach} / ${tt.return_seat}* (${tt.return_berth || ""})\n`;
    if (tt.return_pnr) msg += `PNR: ${tt.return_pnr}\n`;
  }
  return `https://wa.me/${digits}?text=${encodeURIComponent(msg)}`;
}

function statusBadge(guest) {
  if (guest.has_file) {
    return `<span class="badge badge-ok">✅ Aadhaar Uploaded</span>`;
  }
  if (guest.aadhaar_status === "sheet_only") {
    return `<span class="badge badge-info">📄 Sheet: Yes (No File)</span>`;
  }
  return `<span class="badge badge-warn">⏳ Pending</span>`;
}

async function loadDashboard() {
  try {
    const res = await fetch("/api/dashboard");
    const data = await res.json();
    state.families = data.families || [];
    state.bookingGroups = data.booking_groups || [];
    state.stats = data.stats || {};

    $("eventTitle").textContent = data.event_title;
    $("eventDate").textContent = data.event_date;
    $("openSheetLink").href = data.sheet_url;

    const sheetPill = $("sheetModePill");
    if (data.write_enabled) {
      sheetPill.textContent = "Sheet: 2-Way Sync Active";
      sheetPill.className = "pill pill-ok";
    } else {
      sheetPill.textContent = "Sheet: Read-Only CSV";
      sheetPill.className = "pill pill-warn";
    }

    const ocrPill = $("ocrModePill");
    if (data.ocr_enabled) {
      ocrPill.textContent = "AI OCR: Gemini Vision";
      ocrPill.className = "pill pill-ok";
    } else {
      ocrPill.textContent = "OCR: Filename Fallback";
      ocrPill.className = "pill pill-warn";
    }

    renderStats();
    renderFamilies();
  } catch (err) {
    showToast("Failed to load dashboard: " + err.message, "err");
  }
}

function renderStats() {
  const s = state.stats;
  if (!s) return;
  $("kpiGroups").textContent = s.total_groups;
  $("kpiFamBreakdown").textContent = `${s.families_received} received • ${s.families_pending} pending`;
  $("kpiGuests").textContent = s.total_guests;
  $("kpiReceived").textContent = s.aadhaar_received_guests;
  $("kpiFilesUploaded").textContent = `${s.aadhaar_files_uploaded} file(s) stored for 1-click download`;
  $("kpiPending").textContent = s.aadhaar_pending_guests;

  $("badgeReceived").textContent = s.aadhaar_received_guests;
  $("badgePending").textContent = s.aadhaar_pending_guests;

  const pct = s.total_guests > 0 ? Math.round((s.aadhaar_received_guests / s.total_guests) * 100) : 0;
  $("progressPct").textContent = `${pct}% (${s.aadhaar_received_guests}/${s.total_guests} guests)`;
  $("progressFill").style.width = `${pct}%`;
}

function renderFamilies() {
  const container = $("familyList");
  const filtered = state.families.filter((f) => {
    if (state.filter === "pending") return f.pending_count > 0;
    if (state.filter === "received") return f.received_count > 0;
    if (state.filter === "train") return (f.coming_by || "").toLowerCase().includes("train");
    return true;
  });

  if (!filtered.length) {
    container.innerHTML = `<div class="loading-state">No families match this filter.</div>`;
    return;
  }

  container.innerHTML = filtered
    .map((f) => {
      const isOpen = state.expandedFamilies.has(f.id);
      const mobText = (f.mobiles || []).slice(0, 2).join(", ");
      const statusHtml =
        f.pending_count === 0
          ? `<span class="badge badge-ok">✅ All ${f.received_count}/${f.members.length}</span>`
          : f.received_count > 0
          ? `<span class="badge badge-info">Partial ${f.received_count}/${f.members.length}</span>`
          : `<span class="badge badge-warn">⏳ 0/${f.members.length}</span>`;

      const isTrainFamily = (f.coming_by || "").toLowerCase().includes("train");
      const membersHtml = isOpen
        ? `<div class="family-members">
            ${f.members
              .map((m) => {
                const mob = m.mobile || (f.mobiles && f.mobiles[0]) || "";
                const waUrl = m.aadhaar_status === "pending" ? formatWhatsAppUrl(mob, m.name, f.family_name) : null;
                const tt = m.train_ticket;
                const trainBadge = tt
                  ? `<span class="badge badge-info">🚆 ${escapeHtml(tt.train_number || tt.train_name || "Train")} ${tt.coach_number ? "• " + escapeHtml(tt.coach_number) : ""}${tt.seat_number ? "/" + escapeHtml(tt.seat_number) : ""}${tt.berth_type ? " (" + escapeHtml(tt.berth_type) + ")" : ""}</span>`
                  : "";
                const ticketWaUrl = tt ? formatTicketWhatsAppUrl(mob, m.name, f.family_name, tt) : null;
                const ageTag = m.is_senior
                  ? `<span class="badge badge-warn">👴 Senior (${m.age}${m.aadhaar_gender ? m.aadhaar_gender[0].toUpperCase() : ""})</span>`
                  : m.age !== null && m.age !== undefined
                  ? `<span class="badge badge-info">${m.age}${m.aadhaar_gender ? m.aadhaar_gender[0].toUpperCase() : ""}</span>`
                  : "";
                const currentBg = (m.booking_group || "").toUpperCase();
                const groupOptions = state.bookingGroups
                  .map((g) => {
                    const isCurrent = currentBg === g.name;
                    const isFull = g.count >= g.max && !isCurrent;
                    const tag = g.kind === "early" ? "🚀" : g.kind === "senior" ? "👴" : "👤";
                    return `<option value="${g.name}" ${isCurrent ? "selected" : ""} ${isFull ? "disabled" : ""}>${tag} ${g.name} (${g.count}/${g.max}${isFull ? " FULL" : ""})</option>`;
                  })
                  .join("");
                return `
                  <div class="member-row">
                    <div class="member-info">
                      <strong>${escapeHtml(m.aadhaar_extracted_name || m.name)}</strong>
                      <span>${mob ? "📞 " + escapeHtml(mob) : "No mobile"}${m.aadhaar_last4 ? " • XXXX-" + escapeHtml(m.aadhaar_last4) : ""}</span>
                      ${ageTag}
                      ${trainBadge}
                    </div>
                    <div class="member-actions">
                      ${statusBadge(m)}
                      <select class="search-input" style="padding:5px 8px;font-size:0.78rem;width:auto" onchange="assignGuestBookingGroup(${m.id}, this.value, this)" title="Assign 6-person booking group">
                        <option value="">Group: —</option>
                        ${groupOptions}
                      </select>
                      ${
                        m.has_file
                          ? `<a href="/api/aadhaar/download/${m.id}" class="btn btn-primary btn-sm">⬇ Download</a>
                             <button class="btn btn-ghost btn-sm" title="Replace Aadhaar file" onclick="triggerDirectUpload(${m.id}, true)">🔄</button>
                             <button class="btn btn-ghost btn-sm" title="Clear uploaded Aadhaar" onclick="clearGuestAadhaar(${m.id}, '${escapeHtml(m.name).replace(/'/g, "\\'")}')">🗑</button>`
                          : `<button class="btn btn-ghost btn-sm" onclick="triggerDirectUpload(${m.id}, false)">📤 Upload</button>`
                      }
                      ${
                        isTrainFamily
                          ? `<button class="btn btn-secondary btn-sm" onclick="openTrainModal(${f.id}, ${m.id})">🚆 ${tt ? "Edit Train" : "Assign Train"}</button>`
                          : ""
                      }
                      ${
                        ticketWaUrl
                          ? `<a href="${ticketWaUrl}" target="_blank" rel="noopener" class="btn btn-whatsapp btn-sm" title="Share train ticket on WhatsApp">📲 Ticket WA</a>`
                          : ""
                      }
                      ${
                        waUrl
                          ? `<a href="${waUrl}" target="_blank" rel="noopener" class="btn btn-whatsapp btn-sm">WhatsApp</a>`
                          : ""
                      }
                      <button class="btn btn-ghost btn-sm" style="color:#b91c1c" title="Remove member" onclick="removeMember(${m.id}, '${escapeHtml(m.name).replace(/'/g, "\\'")}')">✕</button>
                    </div>
                  </div>
                `;
              })
              .join("")}
            <div class="member-row" style="background:var(--bg);border:1px dashed var(--border);margin-top:4px">
              <div style="display:flex;gap:8px;flex:1;flex-wrap:wrap">
                <input type="text" id="addName_${f.id}" class="search-input" style="padding:7px 10px;font-size:0.82rem;flex:2;min-width:160px" placeholder="Add extra member name..." />
                <input type="text" id="addMob_${f.id}" class="search-input" style="padding:7px 10px;font-size:0.82rem;flex:1;min-width:130px" placeholder="Mobile (optional)" />
              </div>
              <button class="btn btn-secondary btn-sm" onclick="addMemberToFamily(${f.id})">+ Add Member</button>
            </div>
          </div>`
        : "";

      return `
        <div class="family-card">
          <div class="family-head" onclick="toggleFamily(${f.id})">
            <div class="family-title">
              <span class="group-num">#${escapeHtml(f.group_no || f.sheet_row)}</span>
              <strong>${escapeHtml(f.family_name)}</strong>
              <span style="font-size:0.8rem;color:var(--muted)">(${f.person_count} guests${mobText ? " • " + escapeHtml(mobText) : ""})</span>
            </div>
            <div class="family-meta">
              <select class="search-input" style="padding:4px 8px;font-size:0.76rem;width:auto" onclick="event.stopPropagation()" onchange="updateFamilyTravelMode(${f.id}, this.value)" title="Travel mode (syncs with Google Sheet)">
                <option value="" ${!f.coming_by ? "selected" : ""}>Travel: —</option>
                <option value="Train" ${(f.coming_by || "").toLowerCase().includes("train") ? "selected" : ""}>🚆 Train</option>
                <option value="Own Vehicle" ${(f.coming_by || "").toLowerCase().includes("own") ? "selected" : ""}>🚗 Own Vehicle</option>
              </select>
              ${statusHtml}
              <span style="font-size:0.82rem;color:var(--muted)">${isOpen ? "▲" : "▼"}</span>
            </div>
          </div>
          ${membersHtml}
        </div>
      `;
    })
    .join("");
}

window.toggleFamily = function (famId) {
  if (state.expandedFamilies.has(famId)) {
    state.expandedFamilies.delete(famId);
  } else {
    state.expandedFamilies.add(famId);
  }
  renderFamilies();
};

window.addMemberToFamily = async function (famId) {
  const nameEl = $(`addName_${famId}`);
  const mobEl = $(`addMob_${famId}`);
  const name = (nameEl?.value || "").trim();
  const mobile = (mobEl?.value || "").trim();
  if (!name) {
    showToast("Please enter member name.", "err");
    nameEl?.focus();
    return;
  }
  try {
    const res = await fetch(`/api/families/${famId}/guests`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, mobile }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to add member");
    showToast(`Added ${name} & updated Google Sheet!`, "ok");
    state.expandedFamilies.add(famId);
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
};

window.removeMember = async function (guestId, guestName) {
  if (!confirm(`Remove "${guestName}" from this family? This will also update the Google Sheet count.`)) {
    return;
  }
  try {
    const res = await fetch(`/api/guests/${guestId}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to remove member");
    showToast(`Removed ${guestName} & updated Google Sheet.`, "ok");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
};

window.triggerDirectUpload = function (guestId, forceDup = false) {
  state.directUploadGuestId = guestId;
  state.directUploadForceDup = Boolean(forceDup);
  $("directUploadInput").value = "";
  $("directUploadInput").click();
};

window.clearGuestAadhaar = async function (guestId, guestName) {
  if (!confirm(`Clear the uploaded Aadhaar file for "${guestName}"? (Guest stays in the family as Pending.)`)) {
    return;
  }
  try {
    const res = await fetch(`/api/aadhaar/${guestId}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to clear file");
    showToast(`Cleared Aadhaar file for ${guestName}.`, "ok");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
};

window.updateFamilyTravelMode = async function (famId, comingBy) {
  try {
    const res = await fetch(`/api/families/${famId}/travel-mode`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ coming_by: comingBy }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to update travel mode");
    showToast(`Travel mode set to "${comingBy || "Not Set"}" & synced!`, "ok");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
};

window.assignGuestBookingGroup = async function (guestId, groupName, selectEl) {
  try {
    const res = await fetch(`/api/guests/${guestId}/booking-group`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ booking_group: groupName }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to assign booking group");
    }
    showToast(
      groupName ? `Assigned to ${groupName}!` : "Removed from booking group.",
      "ok"
    );
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
    await loadDashboard();
  }
};

$("directUploadInput").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file || !state.directUploadGuestId) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("guest_id", state.directUploadGuestId);
  fd.append("auto_confirm", "true");
  if (state.directUploadForceDup) fd.append("force_duplicate", "true");
  showToast(`Uploading ${file.name}...`);
  try {
    const res = await fetch("/api/aadhaar/upload", { method: "POST", body: fd });
    const rawText = await res.text();
    let data = {};
    try { data = JSON.parse(rawText); } catch { data = { detail: rawText || `Server error (${res.status})` }; }
    if (!res.ok) {
      if (res.status === 404) await loadDashboard();
      throw new Error(data.detail || "Upload failed");
    }
    if (data.needs_confirmation && data.duplicate_warning) {
      if (confirm(`${data.duplicate_warning}\n\nClick OK to save it anyway, or Cancel to skip.`)) {
        await fetch("/api/aadhaar/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            pending_file_id: data.pending_file_id,
            guest_id: state.directUploadGuestId,
            extracted: data.extracted,
          }),
        });
        showToast("Saved Aadhaar!", "ok");
      }
      await loadDashboard();
      return;
    }
    showToast(`Saved Aadhaar for ${data.saved_info.guest_name}!`, "ok");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
});

// Search with Auto-Suggest
let searchTimer = null;
const searchInput = $("guestSearchInput");
const searchDropdown = $("searchDropdown");
const clearSearchBtn = $("clearSearchBtn");

searchInput.addEventListener("input", () => {
  const q = searchInput.value.trim();
  clearSearchBtn.classList.toggle("hidden", !q);
  clearTimeout(searchTimer);
  if (!q) {
    searchDropdown.classList.add("hidden");
    return;
  }
  searchTimer = setTimeout(() => runGuestSearch(q), 150);
});

clearSearchBtn.addEventListener("click", () => {
  searchInput.value = "";
  clearSearchBtn.classList.add("hidden");
  searchDropdown.classList.add("hidden");
  $("selectedGuestCard").classList.add("hidden");
});

document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-box-wrap")) {
    searchDropdown.classList.add("hidden");
  }
});

async function runGuestSearch(q) {
  try {
    const res = await fetch(`/api/guests/search?q=${encodeURIComponent(q)}`);
    const data = await res.json();
    const results = data.results || [];
    if (!results.length) {
      searchDropdown.innerHTML = `<div class="search-item"><div class="search-item-main"><strong>No matching guest found</strong><span>Try family name or mobile number</span></div></div>`;
      searchDropdown.classList.remove("hidden");
      return;
    }

    searchDropdown.innerHTML = results
      .map((g) => {
        const mob = g.mobile || (g.family_mobiles && g.family_mobiles[0]) || "";
        return `
          <div class="search-item" data-guest-id="${g.id}">
            <div class="search-item-main">
              <strong>${escapeHtml(g.name)}</strong>
              <span>Family: ${escapeHtml(g.family_name)} ${mob ? "• " + escapeHtml(mob) : ""}</span>
            </div>
            <div>
              ${
                g.has_file
                  ? `<a href="/api/aadhaar/download/${g.id}" class="btn btn-primary btn-sm" onclick="event.stopPropagation()">⬇ Download</a>`
                  : statusBadge(g)
              }
            </div>
          </div>
        `;
      })
      .join("");

    searchDropdown.querySelectorAll(".search-item[data-guest-id]").forEach((el) => {
      el.addEventListener("click", () => {
        const gid = Number(el.dataset.guestId);
        const guest = results.find((r) => r.id === gid);
        if (guest) selectGuest(guest);
        searchDropdown.classList.add("hidden");
      });
    });

    searchDropdown.classList.remove("hidden");
  } catch (err) {
    console.error(err);
  }
}

function selectGuest(g) {
  const mob = g.mobile || (g.family_mobiles && g.family_mobiles[0]) || "No mobile";
  const waUrl = g.aadhaar_status === "pending" ? formatWhatsAppUrl(mob, g.name, g.family_name) : null;
  const card = $("selectedGuestCard");
  card.innerHTML = `
    <div>
      <strong style="font-size:1rem">${escapeHtml(g.name)}</strong>
      <div style="font-size:0.82rem;color:var(--muted)">
        Family #${escapeHtml(g.group_no || g.sheet_row)}: ${escapeHtml(g.family_name)} &bull; 📞 ${escapeHtml(mob)}
        ${g.coming_by ? " &bull; 🚆 " + escapeHtml(g.coming_by) : ""}
      </div>
      <div style="margin-top:6px">${statusBadge(g)}</div>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      ${
        g.has_file
          ? `<a href="/api/aadhaar/download/${g.id}" class="btn btn-primary">⬇ Download Aadhaar Card</a>`
          : `<button class="btn btn-primary" onclick="triggerDirectUpload(${g.id})">📤 Upload Aadhaar Now</button>`
      }
      ${waUrl ? `<a href="${waUrl}" target="_blank" rel="noopener" class="btn btn-whatsapp">WhatsApp Reminder</a>` : ""}
    </div>
  `;
  card.classList.remove("hidden");
}

// Drag & Drop Smart Aadhaar Upload
const dropZone = $("dropZone");
const fileInput = $("aadhaarFileInput");

dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});

dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));

dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  if (e.dataTransfer.files.length) {
    handleBatchUpload(Array.from(e.dataTransfer.files));
  }
});

fileInput.addEventListener("change", () => {
  if (fileInput.files.length) {
    handleBatchUpload(Array.from(fileInput.files));
    fileInput.value = "";
  }
});

async function handleBatchUpload(files) {
  const resultsBox = $("uploadResults");
  for (const file of files) {
    const itemEl = document.createElement("div");
    itemEl.className = "upload-item";
    itemEl.innerHTML = `⏳ Analyzing <strong>${escapeHtml(file.name)}</strong> & checking Google Sheet...`;
    resultsBox.prepend(itemEl);

    const fd = new FormData();
    fd.append("file", file);
    fd.append("auto_confirm", "true");

    try {
      const res = await fetch("/api/aadhaar/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Upload failed");

      if (data.saved) {
        const info = data.saved_info;
        const sheetMsg = data.sheet_sync?.synced_to_sheet
          ? "✅ Google Sheet updated!"
          : "💾 Saved in app (Read-Only Sheet mode)";
        itemEl.className = "upload-item ok";
        itemEl.innerHTML = `
          <div><strong>✅ ${escapeHtml(file.name)}</strong> → Matched <strong>${escapeHtml(info.guest_name)}</strong> (${escapeHtml(info.family_name)})</div>
          <div style="font-size:0.78rem;margin-top:4px">${sheetMsg}</div>
        `;
        showToast(`Matched & saved: ${info.guest_name}`, "ok");
      } else if (data.needs_confirmation) {
        const ext = data.extracted || {};
        const candidates = (data.match && data.match.candidates) || [];
        itemEl.className = "upload-item needs-confirm";
        itemEl.innerHTML = `
          <div><strong>⚠️ Confirm Guest for ${escapeHtml(file.name)}</strong></div>
          ${data.duplicate_warning ? `<div style="font-size:0.8rem;color:#b91c1c;font-weight:700;margin-top:4px">${escapeHtml(data.duplicate_warning)}</div>` : ""}
          <div style="font-size:0.78rem;margin-top:2px">
            Extracted Name: <strong>${escapeHtml(ext.full_name || "Unknown")}</strong>
            ${ext.aadhaar_last4 ? ` • Last 4: ${escapeHtml(ext.aadhaar_last4)}` : ""}
          </div>
          <div class="candidate-list">
            ${candidates
              .map(
                (c) => `
                  <button class="candidate-btn" data-guest-id="${c.guest_id}">
                    ${escapeHtml(c.guest_name)} (${escapeHtml(c.family_name)}) — ${c.score}%
                  </button>
                `
              )
              .join("")}
          </div>
          <div style="margin-top:8px">
            <input type="text" class="search-input manual-pick-input" style="padding:7px 10px;font-size:0.8rem" placeholder="Or type family/guest name (e.g. Arun, Photo-video) to assign..." />
            <div class="candidate-list manual-pick-results"></div>
          </div>
        `;
        itemEl.querySelectorAll(".candidate-btn").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const gid = Number(btn.dataset.guestId);
            await confirmPendingUpload(data.pending_file_id, gid, ext, itemEl, file.name);
          });
        });
        const manualInput = itemEl.querySelector(".manual-pick-input");
        const manualResults = itemEl.querySelector(".manual-pick-results");
        let mTimer = null;
        manualInput.addEventListener("input", () => {
          clearTimeout(mTimer);
          const q = manualInput.value.trim();
          if (!q) { manualResults.innerHTML = ""; return; }
          mTimer = setTimeout(async () => {
            const r = await fetch(`/api/guests/search?q=${encodeURIComponent(q)}`);
            const d = await r.json();
            manualResults.innerHTML = (d.results || []).slice(0, 6).map((g) => `
              <button class="candidate-btn" data-guest-id="${g.id}">
                ${escapeHtml(g.name)} (${escapeHtml(g.family_name)})
              </button>
            `).join("");
            manualResults.querySelectorAll(".candidate-btn").forEach((b) => {
              b.addEventListener("click", async () => {
                await confirmPendingUpload(data.pending_file_id, Number(b.dataset.guestId), ext, itemEl, file.name);
              });
            });
          }, 150);
        });
      }
    } catch (err) {
      itemEl.className = "upload-item needs-confirm";
      itemEl.innerHTML = `❌ <strong>${escapeHtml(file.name)}</strong>: ${escapeHtml(err.message)}`;
    }
  }
  await loadDashboard();
}

async function confirmPendingUpload(pendingFileId, guestId, extracted, itemEl, filename) {
  try {
    const res = await fetch("/api/aadhaar/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        pending_file_id: pendingFileId,
        guest_id: guestId,
        extracted,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Confirm failed");
    const info = data.saved_info;
    itemEl.className = "upload-item ok";
    itemEl.innerHTML = `✅ <strong>${escapeHtml(filename)}</strong> confirmed for <strong>${escapeHtml(info.guest_name)}</strong> (${escapeHtml(info.family_name)})`;
    showToast(`Confirmed ${info.guest_name}!`, "ok");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
}

// Reports Modal & Print
let cachedTrainItems = [];

async function openReport(kind) {
  const modal = $("reportModal");
  $("trainFilterSelect").classList.add("hidden");
  $("bookingGroupFilterSelect").classList.add("hidden");
  $("autoAssignGroupsBtn").classList.add("hidden");
  $("resetGroupsBtn").classList.add("hidden");
  $("modalPrint8A4Btn").classList.toggle("hidden", kind !== "received");
  const titles = {
    received: "✅ Registered Guests — Aadhaar Received (આવી ગયા છે)",
    pending: "⏳ Aadhaar Pending Report (બાકી છે)",
    all: "📋 Full Master Guest List (All Guests)",
  };
  $("modalTitle").textContent = titles[kind] || "Report";
  $("modalSubtitle").textContent = "Loading...";
  $("modalCsvBtn").href =
    kind === "received"
      ? `/api/reports/received?format=xlsx`
      : `/api/reports/${kind}?format=csv`;
  $("modalCsvBtn").textContent = kind === "received" ? "📊 Export Excel (.xlsx)" : "⬇ Export CSV";
  $("modalTableHead").innerHTML = `
    <tr>
      <th>#</th>
      <th>Guest Name</th>
      <th>Family</th>
      <th>Mobile</th>
      <th>Travel</th>
      <th>Status</th>
      <th class="no-print">Action</th>
    </tr>
  `;
  $("modalTableBody").innerHTML = `<tr><td colspan="7" style="text-align:center;padding:24px">Loading report...</td></tr>`;
  modal.classList.remove("hidden");

  try {
    const res = await fetch(`/api/reports/${kind}`);
    const data = await res.json();
    const items = data.items || [];
    $("modalSubtitle").textContent = `Total ${data.count} guest(s) • Printed on ${new Date().toLocaleDateString()}`;

    if (!items.length) {
      $("modalTableBody").innerHTML = `<tr><td colspan="7" style="text-align:center;padding:24px">No guests in this category!</td></tr>`;
      return;
    }

    $("modalTableBody").innerHTML = items
      .map((g, idx) => {
        const mob = g.mobile || (g.family_mobiles && g.family_mobiles[0]) || "";
        const waUrl = g.aadhaar_status === "pending" ? formatWhatsAppUrl(mob, g.name, g.family_name) : null;
        const displayName = g.aadhaar_extracted_name || g.name;
        return `
          <tr>
            <td>${idx + 1}</td>
            <td><strong>${escapeHtml(displayName)}</strong>${g.aadhaar_last4 ? `<div style="font-size:0.75rem;color:var(--muted)">Aadhaar: XXXX-${escapeHtml(g.aadhaar_last4)}</div>` : ""}</td>
            <td>#${escapeHtml(g.group_no || g.sheet_row)} ${escapeHtml(g.family_name)}</td>
            <td>${escapeHtml(mob || "—")}</td>
            <td>${escapeHtml(g.coming_by || "—")}</td>
            <td>${statusBadge(g)}</td>
            <td class="no-print">
              ${
                g.has_file
                  ? `<a href="/api/aadhaar/download/${g.id}" class="btn btn-primary btn-sm">⬇ Download</a>`
                  : waUrl
                  ? `<a href="${waUrl}" target="_blank" rel="noopener" class="btn btn-whatsapp btn-sm">WhatsApp</a>`
                  : `<button class="btn btn-ghost btn-sm" onclick="triggerDirectUpload(${g.id})">📤 Upload</button>`
              }
            </td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    showToast("Failed to load report: " + err.message, "err");
  }
}

$("btnReceivedReport").addEventListener("click", () => openReport("received"));
$("btnPendingReport").addEventListener("click", () => openReport("pending"));
$("btnMasterReport").addEventListener("click", () => openReport("all"));
$("btnSeniorsReport").addEventListener("click", async () => {
  const modal = $("reportModal");
  $("trainFilterSelect").classList.add("hidden");
  $("bookingGroupFilterSelect").classList.add("hidden");
  $("autoAssignGroupsBtn").classList.add("hidden");
  $("resetGroupsBtn").classList.add("hidden");
  $("modalPrint8A4Btn").classList.add("hidden");
  $("modalTitle").textContent = "👴 Senior Citizens Report (Male 60+ / Female 58+ on 8 Mar 2027)";
  $("modalSubtitle").textContent = "Loading...";
  $("modalCsvBtn").href = "/api/reports/seniors?format=csv";
  $("modalCsvBtn").textContent = "⬇ Export CSV";
  $("modalTableHead").innerHTML = `
    <tr>
      <th>#</th>
      <th>Passenger Name</th>
      <th>Age</th>
      <th>DOB</th>
      <th>Gender</th>
      <th>Family</th>
      <th>Mobile</th>
      <th>Travel / Berth</th>
    </tr>
  `;
  $("modalTableBody").innerHTML = `<tr><td colspan="8" style="text-align:center;padding:24px">Loading senior citizens...</td></tr>`;
  modal.classList.remove("hidden");
  try {
    const res = await fetch("/api/reports/seniors");
    const data = await res.json();
    const items = data.items || [];
    $("modalSubtitle").textContent = `Total ${data.count} Senior Citizen(s) (Male 60+ / Female 58+ as of 8 Mar 2027)`;
    if (!items.length) {
      $("modalTableBody").innerHTML = `<tr><td colspan="8" style="text-align:center;padding:24px">No Senior Citizens (Male 60+ / Female 58+) found in uploaded Aadhaar DOBs yet.</td></tr>`;
      return;
    }
    $("modalTableBody").innerHTML = items
      .map(
        (s, idx) => `
          <tr>
            <td>${idx + 1}</td>
            <td><strong>${escapeHtml(s.guest_name)}</strong></td>
            <td><strong>${s.age} yrs</strong></td>
            <td>${escapeHtml(s.dob || "—")}</td>
            <td>${escapeHtml(s.gender || "—")}</td>
            <td>#${escapeHtml(s.group_no)} ${escapeHtml(s.family_name)}</td>
            <td>${escapeHtml(s.mobile || "—")}</td>
            <td>${escapeHtml(s.coming_by || "—")}${s.berth_info ? ` • ${escapeHtml(s.berth_info)}` : ""}</td>
          </tr>
        `
      )
      .join("");
  } catch (err) {
    showToast("Failed to load senior citizens report: " + err.message, "err");
  }
});

// Booking Groups (6 per group) Report & Excel/Print
async function loadBookingGroupsReport() {
  const modal = $("reportModal");
  const filterVal = $("bookingGroupFilterSelect").value || "all";
  $("trainFilterSelect").classList.add("hidden");
  $("modalPrint8A4Btn").classList.add("hidden");
  $("bookingGroupFilterSelect").classList.remove("hidden");
  $("autoAssignGroupsBtn").classList.remove("hidden");
  $("resetGroupsBtn").classList.remove("hidden");

  // Rebuild filter options with all EARLY-*, SR-* and GEN-* groups
  const baseOpts = [
    `<option value="all" ${filterVal === "all" ? "selected" : ""}>All Booking Groups</option>`,
    `<option value="early" ${filterVal === "early" ? "selected" : ""}>Early Going (EARLY-*)</option>`,
    `<option value="senior" ${filterVal === "senior" ? "selected" : ""}>Senior Groups (SR-*)</option>`,
    `<option value="general" ${filterVal === "general" ? "selected" : ""}>General Groups (GEN-*)</option>`,
    `<option value="unassigned" ${filterVal === "unassigned" ? "selected" : ""}>Unassigned Only</option>`,
  ];
  const groupOpts = state.bookingGroups.map(
    (g) => `<option value="${g.name}" ${filterVal === g.name ? "selected" : ""}>${g.name} (${g.count}/${g.max})</option>`
  );
  $("bookingGroupFilterSelect").innerHTML = baseOpts.concat(groupOpts).join("");

  $("modalTitle").textContent =
    filterVal === "early"
      ? "🚀 Early Going Passengers Report (Separate Departure)"
      : "🎫 Ticket Booking Master Sheet (6 Passengers / Group)";
  $("modalSubtitle").textContent = "Loading...";
  $("modalCsvBtn").href = `/api/reports/booking-groups?group=${encodeURIComponent(filterVal)}&format=xlsx`;
  $("modalCsvBtn").textContent = "📊 Export Excel (.xlsx)";
  $("modalTableHead").innerHTML = `
    <tr>
      <th>Group</th>
      <th>#</th>
      <th>Passenger Name</th>
      <th>Age</th>
      <th>Gender</th>
      <th>Mobile (1 / Group)</th>
    </tr>
  `;
  $("modalTableBody").innerHTML = `<tr><td colspan="6" style="text-align:center;padding:24px">Loading booking groups...</td></tr>`;
  modal.classList.remove("hidden");

  try {
    const res = await fetch(`/api/reports/booking-groups?group=${encodeURIComponent(filterVal)}`);
    const data = await res.json();
    const items = data.items || [];
    const groupMobiles = data.group_mobiles || {};
    $("modalSubtitle").textContent = `Total ${data.count} passenger(s) • 1 Mobile per 6-person group (for OTP/cancellation) • Print ALL in one sheet`;
    if (!items.length) {
      $("modalTableBody").innerHTML = `<tr><td colspan="6" style="text-align:center;padding:24px">No passengers in this selection.</td></tr>`;
      return;
    }

    let html = "";
    let lastGroup = null;
    let slotNum = 0;
    for (const r of items) {
      if (r.booking_group !== lastGroup) {
        lastGroup = r.booking_group;
        slotNum = 0;
        const grpCount = items.filter((x) => x.booking_group === lastGroup).length;
        const isSr = lastGroup.startsWith("SR-");
        const isEarly = lastGroup.startsWith("EARLY-");
        const mobs = groupMobiles[lastGroup] || [];
        const mobBanner = mobs.length ? ` • 📞 ${mobs.join(", ")}` : "";
        html += `
          <tr style="background:${isEarly ? "#dcfce7" : isSr ? "#fef3c7" : "#eef2ff"}">
            <td colspan="6" style="font-weight:800;color:var(--indigo);padding:9px 10px">
              ${isEarly ? "🚀" : isSr ? "👴" : lastGroup === "UNASSIGNED" ? "⏳" : "👤"} ${escapeHtml(lastGroup)}
              <span style="font-weight:600;font-size:0.8rem;margin-left:6px">(${grpCount}${lastGroup === "UNASSIGNED" ? "" : "/6"})${escapeHtml(mobBanner)}</span>
            </td>
          </tr>
        `;
      }
      slotNum += 1;
      html += `
        <tr>
          <td><strong>${escapeHtml(r.booking_group)}</strong></td>
          <td>${slotNum}</td>
          <td><strong>${escapeHtml(r.guest_name)}</strong></td>
          <td>${r.age !== "" ? escapeHtml(String(r.age)) : "—"}</td>
          <td>${escapeHtml(r.gender || "—")}</td>
          <td>${escapeHtml(r.booking_mobile || "—")}</td>
        </tr>
      `;
    }
    $("modalTableBody").innerHTML = html;
  } catch (err) {
    showToast("Failed to load booking groups: " + err.message, "err");
  }
}

$("btnBookingGroupsReport").addEventListener("click", () => {
  $("bookingGroupFilterSelect").value = "all";
  loadBookingGroupsReport();
});
$("btnEarlyGoingReport").addEventListener("click", () => {
  $("bookingGroupFilterSelect").value = "early";
  loadBookingGroupsReport();
});
$("bookingGroupFilterSelect").addEventListener("change", loadBookingGroupsReport);

$("autoAssignGroupsBtn").addEventListener("click", async () => {
  if (!confirm("Auto-assign all currently UNASSIGNED passengers into 6-person groups (Senior Male 60+ / Female 58+ into SR-*, others into GEN-*)?\n\nAlready assigned passengers will stay in their chosen groups.")) {
    return;
  }
  try {
    const res = await fetch("/api/booking-groups/auto-assign", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Auto-assign failed");
    showToast(`Assigned ${data.assigned_count} passengers (${data.senior_assigned} Senior, ${data.general_assigned} General)!`, "ok");
    await loadDashboard();
    await loadBookingGroupsReport();
  } catch (err) {
    showToast(err.message, "err");
  }
});

$("resetGroupsBtn").addEventListener("click", async () => {
  if (!confirm("Clear ALL assigned booking groups so everyone becomes Unassigned?")) {
    return;
  }
  try {
    const res = await fetch("/api/booking-groups/reset", { method: "POST" });
    if (!res.ok) throw new Error("Failed to reset groups");
    showToast("All booking groups reset to Unassigned!", "ok");
    await loadDashboard();
    await loadBookingGroupsReport();
  } catch (err) {
    showToast(err.message, "err");
  }
});
$("modalPrintBtn").addEventListener("click", () => window.print());
$("modalCloseBtn").addEventListener("click", () => $("reportModal").classList.add("hidden"));
$("modalBackdrop").addEventListener("click", () => $("reportModal").classList.add("hidden"));

// Train Ticket Modal & Train Chart Report
let activeTrainGuestId = null;

window.openTrainModal = function (famId, guestId) {
  const fam = state.families.find((f) => f.id === famId);
  const member = fam && fam.members.find((m) => m.id === guestId);
  if (!fam || !member) return;

  activeTrainGuestId = guestId;
  $("trainModalTitle").textContent = `🚆 Train Ticket — ${member.name}`;
  $("trainModalSub").textContent = `Family #${fam.group_no || fam.sheet_row}: ${fam.family_name}`;

  const tt = member.train_ticket || {};
  $("ttTrainNo").value = tt.train_number || "";
  $("ttTrainName").value = tt.train_name || "";
  $("ttDate").value = tt.travel_date || "";
  $("ttTime").value = tt.departure_time || "";
  $("ttFrom").value = tt.departure_station || "";
  $("ttTo").value = tt.arrival_station || "";
  $("ttCoach").value = tt.coach_number || "";
  $("ttSeat").value = tt.seat_number || "";
  $("ttBerth").value = tt.berth_type || "";
  $("ttPnr").value = tt.pnr || "";
  $("ttRetTrainNo").value = tt.return_train_number || "";
  $("ttRetTrainName").value = tt.return_train_name || "";
  $("ttRetDate").value = tt.return_date || "";
  $("ttRetTime").value = tt.return_time || "";
  $("ttRetFrom").value = tt.return_from || "";
  $("ttRetTo").value = tt.return_to || "";
  $("ttRetCoach").value = tt.return_coach || "";
  $("ttRetSeat").value = tt.return_seat || "";
  $("ttRetBerth").value = tt.return_berth || "";
  $("ttRetPnr").value = tt.return_pnr || "";
  $("ttApplyFamily").checked = false;

  $("trainModal").classList.remove("hidden");
};

$("trainModalCloseBtn").addEventListener("click", () => $("trainModal").classList.add("hidden"));
$("trainModalBackdrop").addEventListener("click", () => $("trainModal").classList.add("hidden"));

$("trainForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!activeTrainGuestId) return;
  const payload = {
    train_number: $("ttTrainNo").value.trim(),
    train_name: $("ttTrainName").value.trim(),
    travel_date: $("ttDate").value.trim(),
    departure_time: $("ttTime").value.trim(),
    departure_station: $("ttFrom").value.trim(),
    arrival_station: $("ttTo").value.trim(),
    coach_number: $("ttCoach").value.trim(),
    seat_number: $("ttSeat").value.trim(),
    berth_type: $("ttBerth").value,
    pnr: $("ttPnr").value.trim(),
    return_train_number: $("ttRetTrainNo").value.trim(),
    return_train_name: $("ttRetTrainName").value.trim(),
    return_date: $("ttRetDate").value.trim(),
    return_time: $("ttRetTime").value.trim(),
    return_from: $("ttRetFrom").value.trim(),
    return_to: $("ttRetTo").value.trim(),
    return_coach: $("ttRetCoach").value.trim(),
    return_seat: $("ttRetSeat").value.trim(),
    return_berth: $("ttRetBerth").value,
    return_pnr: $("ttRetPnr").value.trim(),
    apply_common_to_family: $("ttApplyFamily").checked,
  };
  try {
    const res = await fetch(`/api/guests/${activeTrainGuestId}/train`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to save train ticket");
    showToast("Train ticket saved & Google Sheet updated!", "ok");
    $("trainModal").classList.add("hidden");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
});

function renderTrainReportRows() {
  const mode = $("trainFilterSelect").value;
  const filtered = cachedTrainItems.filter((r) => {
    const isAssigned = Boolean(r.train_number || r.train_name || r.coach_number || r.seat_number);
    if (mode === "assigned") return isAssigned;
    if (mode === "unassigned") return !isAssigned;
    return true;
  });
  const assignedCount = cachedTrainItems.filter((r) => Boolean(r.train_number || r.train_name || r.coach_number || r.seat_number)).length;
  $("modalSubtitle").textContent = `Showing ${filtered.length} passenger(s) (${assignedCount} assigned / ${cachedTrainItems.length} total Train guests)`;

  if (!filtered.length) {
    $("modalTableBody").innerHTML = `<tr><td colspan="9" style="text-align:center;padding:24px">No passengers match this filter.</td></tr>`;
    return;
  }

  $("modalTableBody").innerHTML = filtered
    .map((r, idx) => {
      const trainLabel = r.train_number || r.train_name ? `${r.train_number} ${r.train_name}`.trim() : "—";
      const dateTime = r.travel_date || r.departure_time ? `${r.travel_date} ${r.departure_time}`.trim() : "—";
      const route = r.departure_station || r.arrival_station ? `${r.departure_station || "?"} → ${r.arrival_station || "?"}` : "—";
      const seatInfo =
        r.coach_number || r.seat_number || r.berth_type
          ? `<strong>${escapeHtml(r.coach_number || "—")}</strong> / ${escapeHtml(r.seat_number || "—")} ${r.berth_type ? `(${escapeHtml(r.berth_type)})` : ""}`
          : `<span class="badge badge-warn">Not Assigned</span>`;
      return `
        <tr>
          <td>${idx + 1}</td>
          <td><strong>${escapeHtml(r.guest_name)}</strong></td>
          <td>#${escapeHtml(r.group_no)} ${escapeHtml(r.family_name)}</td>
          <td>${escapeHtml(r.mobile || "—")}</td>
          <td>${escapeHtml(trainLabel)}</td>
          <td>${escapeHtml(dateTime)}</td>
          <td>${escapeHtml(route)}</td>
          <td>${seatInfo}</td>
          <td>${escapeHtml(r.pnr || "—")}</td>
        </tr>
      `;
    })
    .join("");
}

$("trainFilterSelect").addEventListener("change", renderTrainReportRows);

$("btnTrainReport").addEventListener("click", async () => {
  const modal = $("reportModal");
  $("modalPrint8A4Btn").classList.add("hidden");
  $("bookingGroupFilterSelect").classList.add("hidden");
  $("autoAssignGroupsBtn").classList.add("hidden");
  $("resetGroupsBtn").classList.add("hidden");
  $("modalTitle").textContent = "🚆 Train Assigned Chart (Passenger • Train • Coach • Seat)";
  $("modalSubtitle").textContent = "Loading...";
  $("modalCsvBtn").href = "/api/reports/train?format=csv";
  $("modalCsvBtn").textContent = "⬇ Export CSV";
  $("trainFilterSelect").classList.remove("hidden");
  $("trainFilterSelect").value = "all";
  $("modalTableHead").innerHTML = `
    <tr>
      <th>#</th>
      <th>Passenger Name</th>
      <th>Family</th>
      <th>Mobile</th>
      <th>Train No &amp; Name</th>
      <th>Date &amp; Time</th>
      <th>From → To</th>
      <th>Coach / Seat / Berth</th>
      <th>PNR</th>
    </tr>
  `;
  $("modalTableBody").innerHTML = `<tr><td colspan="9" style="text-align:center;padding:24px">Loading train chart...</td></tr>`;
  modal.classList.remove("hidden");
  try {
    const res = await fetch("/api/reports/train");
    const data = await res.json();
    cachedTrainItems = data.items || [];
    renderTrainReportRows();
  } catch (err) {
    showToast("Failed to load train chart: " + err.message, "err");
  }
});

// Filter Tabs
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.filter = btn.dataset.filter;
    renderFamilies();
  });
});

// Sync & ZIP buttons
$("syncBtn").addEventListener("click", async () => {
  const btn = $("syncBtn");
  btn.disabled = true;
  btn.textContent = "↻ Syncing...";
  try {
    const res = await fetch("/api/sync", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Sync failed");
    showToast(`Synced ${data.families} groups & ${data.guests} guests!`, "ok");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "↻ Sync Sheet";
  }
});

$("zipBtn").addEventListener("click", () => {
  if (!state.stats || state.stats.aadhaar_files_uploaded === 0) {
    showToast("No Aadhaar files uploaded yet to download as ZIP.", "err");
    return;
  }
  window.location.href = "/api/aadhaar/download-all-zip";
});

$("rescanOcrBtn").addEventListener("click", async () => {
  const btn = $("rescanOcrBtn");
  btn.disabled = true;
  btn.textContent = "✨ Scanning...";
  try {
    const res = await fetch("/api/aadhaar/rescan-missing", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Re-scan failed");
    if (data.total_missing === 0) {
      showToast("All uploaded Aadhaar cards already have OCR details!", "ok");
    } else if (data.quota_hit) {
      showToast(`Updated ${data.updated}. Gemini daily quota reached (${data.remaining} remaining).`, "err");
    } else {
      showToast(`Re-scanned & updated ${data.updated} Aadhaar card(s)!`, "ok");
    }
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Re-Scan OCR";
  }
});

// Add New Family / Individual Modal
$("btnAddFamily").addEventListener("click", () => {
  $("addFamilyForm").reset();
  $("nfPersons").value = "1";
  $("addFamilyModal").classList.remove("hidden");
  $("nfName").focus();
});
$("addFamilyCloseBtn").addEventListener("click", () => $("addFamilyModal").classList.add("hidden"));
$("addFamilyBackdrop").addEventListener("click", () => $("addFamilyModal").classList.add("hidden"));

$("addFamilyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    family_name: $("nfName").value.trim(),
    person_count: Math.max(1, Number($("nfPersons").value) || 1),
    coming_by: $("nfComingBy").value,
    mobiles: $("nfMobiles").value.trim(),
    member_names: $("nfMembers").value.trim(),
    remarks: $("nfRemarks").value.trim(),
  };
  try {
    const res = await fetch("/api/families", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to add group");
    showToast(`Added ${data.family.family_name} & synced to Google Sheet!`, "ok");
    state.expandedFamilies.add(data.family.family_id);
    $("addFamilyModal").classList.add("hidden");
    await loadDashboard();
  } catch (err) {
    showToast(err.message, "err");
  }
});

// Initial load
loadDashboard();
