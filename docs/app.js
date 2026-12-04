import {
  buildOfflinePremiumList,
  filterCinemas,
  formatDistance,
  mergeAmapWithPremium,
  sortCinemas,
  wgs84ToGcj02,
} from "./geo.js";

const STORAGE_KEY = "av5_amap_key";
const PAGE_BATCH_SIZE = 30;
const CACHE_TTL_MS = 5 * 60 * 1000;

const SHANGHAI_PRESETS = [
  { name: "人民广场", lng: 121.473701, lat: 31.230416 },
  { name: "陆家嘴", lng: 121.499763, lat: 31.23958 },
  { name: "徐家汇", lng: 121.437217, lat: 31.194628 },
  { name: "静安寺", lng: 121.446537, lat: 31.223502 },
  { name: "五角场", lng: 121.514276, lat: 31.300561 },
  { name: "张江高科", lng: 121.587777, lat: 31.201624 },
  { name: "虹桥枢纽", lng: 121.318908, lat: 31.194025 },
  { name: "静安大融城", lng: 121.426509, lat: 31.279866 },
  { name: "松江新城", lng: 121.231438, lat: 31.030847 },
];

const CATEGORY_TAG_MAP = {
  imax_laser: { label: "激光 IMAX", cls: "tag-imax-laser" },
  dolby: { label: "杜比影院", cls: "tag-dolby" },
  cinity_led: { label: "CINITY LED", cls: "tag-cinity" },
  cinity_laser: { label: "CINITY/LUXE", cls: "tag-cinity" },
  imax_digital: { label: "数字 IMAX", cls: "tag-imax-digital" },
};

const state = {
  amapKey: "",
  premiumHalls: [],
  origin: {
    lng: SHANGHAI_PRESETS[0].lng,
    lat: SHANGHAI_PRESETS[0].lat,
    label: "上海 · 人民广场（默认基准点）",
    presetName: "人民广场",
  },
  radiusMeters: 30000,
  sortBy: "recommend",
  category: "all",
  keyword: "",
  rawCinemas: [],
  visibleLimit: PAGE_BATCH_SIZE,
  amapLoadedCount: 0,
  isAmapMode: false,
  loading: false,
  cache: new Map(),
};

const els = {
  modeBadge: document.getElementById("mode-badge"),
  locationDisplay: document.getElementById("location-display"),
  radiusSelect: document.getElementById("radius-select"),
  locateBtn: document.getElementById("locate-btn"),
  addressForm: document.getElementById("address-form"),
  addressInput: document.getElementById("address-input"),
  presetChips: document.getElementById("preset-chips"),
  keyCallout: document.getElementById("key-callout"),
  calloutConfigBtn: document.getElementById("callout-config-btn"),
  alertBanner: document.getElementById("alert-banner"),
  keywordInput: document.getElementById("keyword-input"),
  sortTabs: document.getElementById("sort-tabs"),
  categoryChips: document.getElementById("category-chips"),
  statsBar: document.getElementById("stats-bar"),
  cinemaList: document.getElementById("cinema-list"),
  loadMoreWrap: document.getElementById("load-more-wrap"),
  loadMoreBtn: document.getElementById("load-more-btn"),
  openSettingsBtn: document.getElementById("open-settings-btn"),
  closeSettingsBtn: document.getElementById("close-settings-btn"),
  settingsModal: document.getElementById("settings-modal"),
  amapKeyInput: document.getElementById("amap-key-input"),
  saveKeyBtn: document.getElementById("save-key-btn"),
  clearKeyBtn: document.getElementById("clear-key-btn"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showAlert(msg) {
  if (!msg) {
    els.alertBanner.textContent = "";
    els.alertBanner.classList.add("hidden");
    return;
  }
  els.alertBanner.textContent = msg;
  els.alertBanner.classList.remove("hidden");
}

function ingestHashKey() {
  const hash = window.location.hash || "";
  if (hash.startsWith("#")) {
    const params = new URLSearchParams(hash.slice(1));
    const hashKey = (params.get("amap_key") || params.get("k") || "").trim();
    if (hashKey) {
      localStorage.setItem(STORAGE_KEY, hashKey);
      history.replaceState(null, "", window.location.pathname + window.location.search);
    }
  }
  state.amapKey = (localStorage.getItem(STORAGE_KEY) || "").trim();
  els.amapKeyInput.value = state.amapKey;
}

function updateModeUi() {
  if (state.amapKey) {
    els.keyCallout.classList.add("hidden");
    if (state.isAmapMode) {
      els.modeBadge.className = "mode-badge mode-online";
      els.modeBadge.textContent = `🟢 高德全城模式 · 已拉取 ${state.amapLoadedCount} 家影院`;
    } else {
      els.modeBadge.className = "mode-badge mode-online";
      els.modeBadge.textContent = "🟢 已配置高德 Key · 准备就绪";
    }
  } else {
    els.keyCallout.classList.remove("hidden");
    els.modeBadge.className = "mode-badge mode-offline";
    els.modeBadge.textContent = `🟡 内置特效厅模式（${state.premiumHalls.length}家旗舰厅 · 未配高德Key）`;
  }
}

function renderPresets() {
  els.presetChips.innerHTML = SHANGHAI_PRESETS.map((p) => {
    const activeCls = state.origin.presetName === p.name ? "active" : "";
    return `<button class="preset-chip ${activeCls}" data-preset="${escapeHtml(p.name)}" type="button">${escapeHtml(p.name)}</button>`;
  }).join("");
}

function formatAmapError(data) {
  const infocode = String(data?.infocode || "");
  const info = String(data?.info || "高德接口请求失败");
  if (infocode === "10001" || info.includes("INVALID_USER_KEY")) {
    return "高德 Key 无效，请检查是否粘贴完整（32位字符）。";
  }
  if (infocode === "10009" || info.includes("USERKEY_PLAT_NOMATCH")) {
    return "高德 Key 平台类型不匹配！请在控制台创建「Web服务」类型的 Key（不是 Web端 JS API）。";
  }
  if (infocode === "10003" || info.includes("DAILY_QUERY_OVER_LIMIT")) {
    return "高德 Key 今日免费额度已用完，已自动回退到内置 28 家精选特效厅。";
  }
  return `高德接口提示异常（${info} ${infocode}），已回退到内置 28 家精选特效厅。`;
}

function sleepMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchAmapPageWithRetry(url) {
  const resp = await fetch(url);
  const data = await resp.json();
  if (
    data.status !== "1" &&
    (String(data.infocode) === "10021" ||
      String(data.info || "").includes("CUQPS_HAS_EXCEEDED_THE_LIMIT"))
  ) {
    await sleepMs(1100);
    const retryResp = await fetch(url);
    return retryResp.json();
  }
  return data;
}

async function fetchAmapAround(key, lng, lat, radiusMeters, onProgress) {
  const cacheKey = `${lng.toFixed(3)},${lat.toFixed(3)}_${radiusMeters}_${key.slice(-6)}`;
  const cached = state.cache.get(cacheKey);
  if (cached && Date.now() - cached.ts < CACHE_TTL_MS) {
    return cached.pois;
  }

  const offset = 25;
  const buildUrl = (page) =>
    `https://restapi.amap.com/v3/place/around?key=${encodeURIComponent(key)}&location=${lng},${lat}&types=080601&radius=${radiusMeters}&offset=${offset}&page=${page}&sortrule=distance&output=json`;

  if (onProgress) onProgress(1, 1);
  const firstData = await fetchAmapPageWithRetry(buildUrl(1));
  if (firstData.status !== "1") {
    throw new Error(formatAmapError(firstData));
  }

  const allPois = [...(firstData.pois || [])];
  const totalCount = Math.min(200, Number(firstData.count || allPois.length));
  const totalPages = Math.min(8, Math.ceil(totalCount / offset));

  // Paced sequential fetching stays safely under Amap's 3 QPS personal-tier limit
  for (let p = 2; p <= totalPages; p += 1) {
    if (allPois.length < (p - 1) * offset) break;
    await sleepMs(360);
    if (onProgress) onProgress(p, totalPages);
    try {
      const pageData = await fetchAmapPageWithRetry(buildUrl(p));
      if (pageData && pageData.status === "1" && Array.isArray(pageData.pois)) {
        allPois.push(...pageData.pois);
      } else {
        break;
      }
    } catch {
      break;
    }
  }

  state.cache.set(cacheKey, { ts: Date.now(), pois: allPois });
  return allPois;
}

async function reverseGeocodeLabel(key, lng, lat) {
  if (!key) return `GPS 坐标 (${lng.toFixed(4)}, ${lat.toFixed(4)})`;
  try {
    const url = `https://restapi.amap.com/v3/geocode/regeo?key=${encodeURIComponent(key)}&location=${lng},${lat}&output=json`;
    const resp = await fetch(url);
    const data = await resp.json();
    if (data.status === "1" && data.regeocode?.formatted_address) {
      return data.regeocode.formatted_address;
    }
  } catch {
    // Fallback to coordinate label
  }
  return `GPS 坐标 (${lng.toFixed(4)}, ${lat.toFixed(4)})`;
}

async function geocodeAddress(key, query) {
  const url = `https://restapi.amap.com/v3/geocode/geo?key=${encodeURIComponent(key)}&city=${encodeURIComponent("上海")}&address=${encodeURIComponent(query)}&output=json`;
  const resp = await fetch(url);
  const data = await resp.json();
  if (data.status !== "1") {
    throw new Error(formatAmapError(data));
  }
  const first = data.geocodes?.[0];
  if (!first?.location) {
    throw new Error(`未在上海找到「${query}」，请尝试更具体的地标或地铁站名。`);
  }
  const [lngStr, latStr] = first.location.split(",");
  return {
    lng: Number(lngStr),
    lat: Number(latStr),
    label: first.formatted_address || query,
  };
}

async function refreshCinemas() {
  state.loading = true;
  state.visibleLimit = PAGE_BATCH_SIZE;
  els.locationDisplay.textContent = state.origin.label;
  els.statsBar.textContent = "正在检索周边影院...";
  showAlert("");

  if (state.amapKey) {
    try {
      const pois = await fetchAmapAround(
        state.amapKey,
        state.origin.lng,
        state.origin.lat,
        state.radiusMeters,
        (page, total) => {
          const radiusKm = Math.round(state.radiusMeters / 1000);
          els.statsBar.textContent =
            total > 1
              ? `正在通过高德检索 ${radiusKm}km 影院（第 ${page}/${total} 页）...`
              : `正在通过高德检索 ${radiusKm}km 影院...`;
        }
      );
      state.rawCinemas = mergeAmapWithPremium(
        pois,
        state.premiumHalls,
        state.origin.lng,
        state.origin.lat,
        state.radiusMeters
      );
      state.isAmapMode = true;
      state.amapLoadedCount = state.rawCinemas.length;
    } catch (err) {
      state.isAmapMode = false;
      state.amapLoadedCount = 0;
      state.rawCinemas = buildOfflinePremiumList(
        state.premiumHalls,
        state.origin.lng,
        state.origin.lat,
        state.radiusMeters
      );
      showAlert(err.message || "高德地图检索失败，已切换为内置 28 家特效厅。");
    }
  } else {
    state.isAmapMode = false;
    state.amapLoadedCount = 0;
    state.rawCinemas = buildOfflinePremiumList(
      state.premiumHalls,
      state.origin.lng,
      state.origin.lat,
      state.radiusMeters
    );
  }

  state.loading = false;
  updateModeUi();
  renderCinemaList();
}

function renderHallBadges(item) {
  const tags = [];
  if (item.match_type === "curated") {
    tags.push(`<span class="tag tag-curated">⭐ 精选特效厅</span>`);
  }
  for (const cat of item.categories || []) {
    const meta = CATEGORY_TAG_MAP[cat];
    if (meta) {
      tags.push(`<span class="tag ${meta.cls}">${escapeHtml(meta.label)}</span>`);
    }
  }
  for (const lbl of item.inferred_labels || []) {
    if (!tags.some((t) => t.includes(lbl.split("(")[0]))) {
      tags.push(`<span class="tag tag-imax-digital">${escapeHtml(lbl)}</span>`);
    }
  }
  if (tags.length === 0) {
    tags.push(`<span class="tag tag-ordinary">常规影院（可购普通/实时排片）</span>`);
  }
  return tags.join("");
}

function renderCinemaCard(item) {
  const isCurated = item.match_type === "curated";
  const subParts = [item.district, item.address].filter(Boolean);
  if (item.curated_name && item.curated_name !== item.name) {
    subParts.unshift(`库内匹配：${item.curated_name}`);
  }

  const hallsHtml = (item.halls || [])
    .map(
      (h) => `
      <div class="hall-box">
        <div class="hall-title">🎬 ${escapeHtml(h.hall_name)} · ${escapeHtml(h.format)}</div>
        <div class="hall-meta">
          <div>📐 银幕：${escapeHtml(h.screen_size)}</div>
          <div>🔊 音响：${escapeHtml(h.audio)}</div>
          <div class="hall-seats">💺 黄金选座：${escapeHtml(h.golden_seats)}</div>
        </div>
        ${h.highlight ? `<div class="hall-highlight">💡 ${escapeHtml(h.highlight)}</div>` : ""}
      </div>
    `
    )
    .join("");

  const extraLines = [];
  if (item.transit) extraLines.push(`🚇 ${escapeHtml(item.transit)}`);
  if (isCurated && item.channels?.length) {
    extraLines.push(`🎫 推荐渠道：${escapeHtml(item.channels.join(" / "))}`);
  }
  if (item.tel) extraLines.push(`📞 ${escapeHtml(item.tel)}`);

  const guideBtn = isCurated
    ? `<a class="action-link" href="${escapeHtml(item.links.cinema_guide)}" target="_blank" rel="noopener noreferrer">3D选座视角</a>`
    : "";

  return `
    <article class="cinema-card ${isCurated ? "is-curated" : ""}">
      <div class="card-head">
        <div class="card-title-wrap">
          <h3 class="card-title">${escapeHtml(item.name)}</h3>
          <div class="card-sub">${escapeHtml(subParts.join(" · "))}</div>
        </div>
        <div class="card-metrics">
          <span class="dist-pill">${escapeHtml(formatDistance(item.distance_m))}</span>
          <span class="score-pill">推荐分 ${item.recommend_score}</span>
        </div>
      </div>

      <div class="badge-row">${renderHallBadges(item)}</div>

      ${hallsHtml ? `<div class="hall-list">${hallsHtml}</div>` : ""}

      ${extraLines.length ? `<div class="cinema-extra">${extraLines.join("<br/>")}</div>` : ""}

      <div class="card-actions">
        <a class="action-link primary-link" href="${escapeHtml(item.links.maoyan_cinema)}" target="_blank" rel="noopener noreferrer">猫眼查该影院场次</a>
        <a class="action-link" href="${escapeHtml(item.links.maoyan_movie)}" target="_blank" rel="noopener noreferrer">复联5总排片</a>
        <a class="action-link" href="${escapeHtml(item.links.taopiaopiao)}" target="_blank" rel="noopener noreferrer">淘票票</a>
        <a class="action-link" href="${escapeHtml(item.links.amap_nav)}" target="_blank" rel="noopener noreferrer">高德导航</a>
        ${guideBtn}
      </div>
    </article>
  `;
}

function renderCinemaList() {
  const filtered = filterCinemas(state.rawCinemas, {
    category: state.category,
    keyword: state.keyword,
  });
  const sorted = sortCinemas(filtered, state.sortBy);
  const curatedCount = sorted.filter((c) => c.match_type === "curated").length;
  const radiusKm = Math.round(state.radiusMeters / 1000);

  const sortLabels = {
    recommend: "综合推荐（特效等级 + 距离）",
    distance: "距离最近",
    spec: "特效硬件顶配",
  };

  els.statsBar.textContent = `${radiusKm}km 内共 ${sorted.length} 家影院（含 ${curatedCount} 家精选特效厅）· 排序：${sortLabels[state.sortBy]}`;

  if (sorted.length === 0) {
    els.cinemaList.innerHTML = `
      <div class="empty-state">
        当前筛选条件下暂无影院。<br/>可尝试放大搜索半径、切换「全部」或清空关键词。
      </div>
    `;
    els.loadMoreWrap.classList.add("hidden");
    return;
  }

  const visibleItems = sorted.slice(0, state.visibleLimit);
  els.cinemaList.innerHTML = visibleItems.map(renderCinemaCard).join("");

  if (sorted.length > visibleItems.length) {
    els.loadMoreBtn.textContent = `加载更多（已显示 ${visibleItems.length} / ${sorted.length} 家）`;
    els.loadMoreWrap.classList.remove("hidden");
  } else {
    els.loadMoreWrap.classList.add("hidden");
  }
}

async function handleLocateClick() {
  if (!navigator.geolocation) {
    showAlert("当前浏览器不支持 GPS 定位，请从下方选择上海常用地标。");
    return;
  }

  els.locateBtn.disabled = true;
  els.locateBtn.textContent = "定位中...";
  showAlert("");

  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const gcj = wgs84ToGcj02(pos.coords.longitude, pos.coords.latitude);
      const label = await reverseGeocodeLabel(state.amapKey, gcj.lng, gcj.lat);
      state.origin = {
        lng: gcj.lng,
        lat: gcj.lat,
        label: `📍 ${label}`,
        presetName: "",
      };
      renderPresets();
      els.locateBtn.disabled = false;
      els.locateBtn.textContent = "📍 GPS定位";
      await refreshCinemas();
    },
    (err) => {
      els.locateBtn.disabled = false;
      els.locateBtn.textContent = "📍 GPS定位";
      const hintMap = {
        1: "未获取定位权限：请在钉钉/系统设置中允许位置权限，或直接点击下方地标/输入位置。",
        2: "定位信号弱或不可用，请重试或从下方选择上海常用地标。",
        3: "定位超时，请重试或直接点击下方地标。",
      };
      showAlert(hintMap[err.code] || "定位失败，请从下方选择地标。");
    },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 }
  );
}

function openSettingsModal() {
  els.amapKeyInput.value = state.amapKey;
  els.settingsModal.classList.remove("hidden");
}

function closeSettingsModal() {
  els.settingsModal.classList.add("hidden");
}

function bindEvents() {
  els.radiusSelect.addEventListener("change", async () => {
    state.radiusMeters = Number(els.radiusSelect.value) || 30000;
    await refreshCinemas();
  });

  els.locateBtn.addEventListener("click", handleLocateClick);

  els.presetChips.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    const preset = SHANGHAI_PRESETS.find((p) => p.name === btn.dataset.preset);
    if (!preset) return;
    state.origin = {
      lng: preset.lng,
      lat: preset.lat,
      label: `上海 · ${preset.name}`,
      presetName: preset.name,
    };
    renderPresets();
    await refreshCinemas();
  });

  els.addressForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const query = els.addressInput.value.trim();
    if (!query) return;
    if (!state.amapKey) {
      const matchedPreset = SHANGHAI_PRESETS.find((p) => p.name.includes(query) || query.includes(p.name));
      if (matchedPreset) {
        state.origin = {
          lng: matchedPreset.lng,
          lat: matchedPreset.lat,
          label: `上海 · ${matchedPreset.name}`,
          presetName: matchedPreset.name,
        };
        renderPresets();
        await refreshCinemas();
        return;
      }
      showAlert("自由地址解析需要高德 Web服务 Key；未配 Key 时可直接使用上方快捷地标或开启 GPS 定位。");
      openSettingsModal();
      return;
    }

    try {
      showAlert("");
      const geo = await geocodeAddress(state.amapKey, query);
      state.origin = {
        lng: geo.lng,
        lat: geo.lat,
        label: `📍 ${geo.label}`,
        presetName: "",
      };
      renderPresets();
      await refreshCinemas();
    } catch (err) {
      showAlert(err.message || "地址解析失败，请更换关键词重试。");
    }
  });

  els.keywordInput.addEventListener("input", () => {
    state.keyword = els.keywordInput.value.trim();
    state.visibleLimit = PAGE_BATCH_SIZE;
    renderCinemaList();
  });

  els.sortTabs.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-sort]");
    if (!btn) return;
    state.sortBy = btn.dataset.sort;
    for (const el of els.sortTabs.querySelectorAll(".sort-btn")) {
      el.classList.toggle("active", el === btn);
    }
    state.visibleLimit = PAGE_BATCH_SIZE;
    renderCinemaList();
  });

  els.categoryChips.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cat]");
    if (!btn) return;
    state.category = btn.dataset.cat;
    for (const el of els.categoryChips.querySelectorAll(".chip")) {
      el.classList.toggle("active", el === btn);
    }
    state.visibleLimit = PAGE_BATCH_SIZE;
    renderCinemaList();
  });

  els.loadMoreBtn.addEventListener("click", () => {
    state.visibleLimit += PAGE_BATCH_SIZE;
    renderCinemaList();
  });

  els.openSettingsBtn.addEventListener("click", openSettingsModal);
  els.calloutConfigBtn.addEventListener("click", openSettingsModal);
  els.closeSettingsBtn.addEventListener("click", closeSettingsModal);
  els.settingsModal.addEventListener("click", (e) => {
    if (e.target === els.settingsModal) closeSettingsModal();
  });

  els.saveKeyBtn.addEventListener("click", async () => {
    const val = els.amapKeyInput.value.trim();
    if (val) {
      localStorage.setItem(STORAGE_KEY, val);
    } else {
      localStorage.removeItem(STORAGE_KEY);
    }
    state.amapKey = val;
    state.cache.clear();
    closeSettingsModal();
    await refreshCinemas();
  });

  els.clearKeyBtn.addEventListener("click", async () => {
    localStorage.removeItem(STORAGE_KEY);
    state.amapKey = "";
    els.amapKeyInput.value = "";
    state.cache.clear();
    closeSettingsModal();
    await refreshCinemas();
  });
}

async function init() {
  ingestHashKey();
  renderPresets();
  bindEvents();

  try {
    const resp = await fetch("./data/shanghai_halls.json");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    state.premiumHalls = await resp.json();
  } catch (err) {
    showAlert(`加载上海特效厅知识库失败：${err.message}`);
    state.premiumHalls = [];
  }

  await refreshCinemas();
}

init();
