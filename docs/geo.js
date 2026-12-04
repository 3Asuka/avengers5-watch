/**
 * Pure geo, matching, scoring, filtering, and sorting utilities for V2 Cinema Radar.
 * Shared by the mobile web app (docs/app.js) and Node unit tests (tests/test_web_geo.mjs).
 */

const PI = Math.PI;
const EARTH_RADIUS_M = 6378137.0;
const GCJ_A = 6378245.0;
const GCJ_EE = 0.00669342162296594323;

function outOfChina(lng, lat) {
  return lng < 72.004 || lng > 137.8347 || lat < 0.8293 || lat > 55.8271;
}

function transformLat(x, y) {
  let ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(y * PI) + 40.0 * Math.sin((y / 3.0) * PI)) * 2.0) / 3.0;
  ret += ((160.0 * Math.sin((y / 12.0) * PI) + 320 * Math.sin((y * PI) / 30.0)) * 2.0) / 3.0;
  return ret;
}

function transformLng(x, y) {
  let ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(x * PI) + 40.0 * Math.sin((x / 3.0) * PI)) * 2.0) / 3.0;
  ret += ((150.0 * Math.sin((x / 12.0) * PI) + 300.0 * Math.sin((x / 30.0) * PI)) * 2.0) / 3.0;
  return ret;
}

/**
 * Convert browser GPS (WGS-84) coordinates to Amap GCJ-02 coordinates.
 */
export function wgs84ToGcj02(lng, lat) {
  const numLng = Number(lng);
  const numLat = Number(lat);
  if (!Number.isFinite(numLng) || !Number.isFinite(numLat)) {
    throw new TypeError("Invalid coordinates for wgs84ToGcj02");
  }
  if (outOfChina(numLng, numLat)) {
    return { lng: numLng, lat: numLat };
  }
  let dLat = transformLat(numLng - 105.0, numLat - 35.0);
  let dLng = transformLng(numLng - 105.0, numLat - 35.0);
  const radLat = (numLat / 180.0) * PI;
  let magic = Math.sin(radLat);
  magic = 1 - GCJ_EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180.0) / (((GCJ_A * (1 - GCJ_EE)) / (magic * sqrtMagic)) * PI);
  dLng = (dLng * 180.0) / ((GCJ_A / sqrtMagic) * Math.cos(radLat) * PI);
  return {
    lng: Number((numLng + dLng).toFixed(6)),
    lat: Number((numLat + dLat).toFixed(6)),
  };
}

/**
 * Compute great-circle distance in meters using Haversine formula.
 */
export function haversineMeters(lng1, lat1, lng2, lat2) {
  const toRad = (deg) => (deg * PI) / 180.0;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return Math.round(2 * EARTH_RADIUS_M * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
}

export function formatDistance(meters) {
  if (!Number.isFinite(meters) || meters < 0) return "--";
  if (meters < 1000) return `${Math.round(meters)} m`;
  return `${(meters / 1000).toFixed(1)} km`;
}

export function normalizeName(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/[\s()（）【】[\]·\-_.，,。/]/g, "");
}

export function parseLocationStr(locStr) {
  if (!locStr || typeof locStr !== "string" || !locStr.includes(",")) return null;
  const [lngStr, latStr] = locStr.split(",");
  const lng = Number(lngStr);
  const lat = Number(latStr);
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return null;
  return { lng, lat };
}

export const BRAND_SYNONYMS = {
  "寰映": ["寰映", "hoyts"],
  "上海影城": ["上海影城", "sho"],
  "正大": ["正大乐", "正大"],
  "华谊兄弟": ["华谊兄弟", "华谊"],
  "万达": ["万达"],
  "百丽宫": ["百丽宫", "palace"],
  "SFC上影": ["sfc", "上影", "永华"],
  "中影国际": ["中影"],
  "CGV": ["cgv"],
  "UME": ["ume"],
};

const NOISE_POI_RE =
  /(私人影院|私人影咖|点播影院|公益电影放映点|家庭影院|vr影院|足浴|家电|电器|^(imax|dolby|cinity)\s*[(（])/i;

function hasBrandMatch(normPoi, brand) {
  if (!brand) return false;
  const tokens = BRAND_SYNONYMS[brand] || [brand];
  return tokens.some((tok) => normPoi.includes(normalizeName(tok)));
}

function inferTagsFromName(name) {
  const upper = String(name || "").toUpperCase();
  const categories = [];
  const labels = [];

  if (upper.includes("IMAX")) {
    if (upper.includes("激光") || upper.includes("COLA") || upper.includes("XT")) {
      categories.push("imax_laser");
      labels.push("IMAX激光(店名识别)");
    } else {
      categories.push("imax_digital");
      labels.push("IMAX(店名识别)");
    }
  }
  if (upper.includes("杜比") || upper.includes("DOLBY")) {
    categories.push("dolby");
    labels.push("杜比(店名识别)");
  }
  if (upper.includes("CINITY") || upper.includes("LUXE")) {
    categories.push("cinity_laser");
    labels.push("CINITY/LUXE(店名识别)");
  }
  if (!labels.length && (upper.includes("巨幕") || upper.includes("LED"))) {
    labels.push("巨幕/LED(店名识别)");
  }
  return { categories, labels };
}

/**
 * Match an Amap cinema POI against curated Shanghai premium halls.
 */
export function matchPremiumCinema(poi, premiumList) {
  const normPoi = normalizeName(poi?.name);
  const normAddr = normalizeName(poi?.address);
  const coords = parseLocationStr(poi?.location);
  if (!normPoi) return null;

  for (const prem of premiumList) {
    const dist = coords
      ? haversineMeters(coords.lng, coords.lat, prem.lng, prem.lat)
      : null;
    if (dist !== null && dist > 2500) {
      continue;
    }

    const aliases = Array.isArray(prem.aliases) ? prem.aliases : [];
    const aliasHit = aliases.some((a) => normPoi.includes(normalizeName(a)));
    if (aliasHit) {
      return prem;
    }

    const brandHit = hasBrandMatch(normPoi, prem.brand);
    if (!brandHit) {
      continue;
    }

    const normLandmark = normalizeName(prem.landmark);
    const landmarkHit =
      normLandmark && (normPoi.includes(normLandmark) || normAddr.includes(normLandmark));

    if (landmarkHit) {
      return prem;
    }
    if (dist !== null && dist <= 450) {
      return prem;
    }
  }
  return null;
}

export function computeRecommendScore(item) {
  const tier = Number(item?.tier_score ?? 24);
  const distM = Math.max(0, Number(item?.distance_m ?? 30000));
  const distBonus = Math.max(0, 32 * (1 - Math.min(distM, 30000) / 30000));
  return Math.round(Math.min(100, tier + distBonus));
}

function buildLinksForCinema(name, lng, lat) {
  const kw = encodeURIComponent(name);
  return {
    maoyan_cinema: `https://m.maoyan.com/apollo/search?searchtype=cinema&kw=${kw}`,
    maoyan_movie: "https://m.maoyan.com/cinema/movie/1474442",
    taopiaopiao: "https://h5.m.taopiaopiao.com/app/moviemain/pages/index/index.html",
    amap_nav: `https://uri.amap.com/marker?position=${lng},${lat}&name=${kw}&coordinate=gaode&callnative=1`,
    cinema_guide: "https://cinema.gaoliang.me/",
  };
}

function buildCuratedItem(prem, poi, coords, distanceM) {
  const categories = [...new Set((prem.halls || []).map((h) => h.category))];
  const displayName = (poi && poi.name) || prem.name;
  const item = {
    id: prem.id,
    name: displayName,
    curated_name: prem.name,
    district: (poi && typeof poi.adname === "string" && poi.adname) || prem.district || "",
    address:
      poi && typeof poi.address === "string" && poi.address ? poi.address : prem.address || "",
    lng: coords.lng,
    lat: coords.lat,
    distance_m: distanceM,
    match_type: "curated",
    tier_score: prem.tier_score ?? 60,
    max_area: prem.max_area ?? 0,
    transit: prem.transit || "",
    channels: prem.channels || ["猫眼", "淘票票"],
    halls: prem.halls || [],
    categories,
    inferred_labels: [],
    tel: poi && typeof poi.tel === "string" ? poi.tel : "",
    links: buildLinksForCinema(displayName, coords.lng, coords.lat),
  };
  item.recommend_score = computeRecommendScore(item);
  return item;
}

function isBetterCuratedPoiName(candidateName, existingName, brand) {
  const hasZh = (s) => /[\u4e00-\u9fff]/.test(String(s || ""));
  const candZh = hasZh(candidateName);
  const existZh = hasZh(existingName);
  if (candZh !== existZh) return candZh;
  if (brand) {
    const candBrand = String(candidateName || "").includes(brand);
    const existBrand = String(existingName || "").includes(brand);
    if (candBrand !== existBrand) return candBrand;
  }
  return false;
}

/**
 * Merge Amap POI results with curated Shanghai premium halls within radiusMeters.
 */
export function mergeAmapWithPremium(
  pois,
  premiumList,
  originLng,
  originLat,
  radiusMeters = 30000
) {
  const seenKeys = new Set();
  const curatedIndexById = new Map();
  const merged = [];

  for (const poi of pois || []) {
    if (!poi?.name || NOISE_POI_RE.test(poi.name)) continue;

    const coords = parseLocationStr(poi?.location);
    if (!coords) continue;

    const distanceM = haversineMeters(originLng, originLat, coords.lng, coords.lat);
    if (distanceM > radiusMeters) continue;

    const dedupKey = poi.id || `${normalizeName(poi.name)}_${coords.lng.toFixed(4)}_${coords.lat.toFixed(4)}`;
    if (seenKeys.has(dedupKey)) continue;
    seenKeys.add(dedupKey);

    const matched = matchPremiumCinema(poi, premiumList);
    if (matched) {
      const candidate = buildCuratedItem(matched, poi, coords, distanceM);
      if (curatedIndexById.has(matched.id)) {
        const existingIdx = curatedIndexById.get(matched.id);
        if (isBetterCuratedPoiName(candidate.name, merged[existingIdx].name, matched.brand)) {
          merged[existingIdx] = candidate;
        }
      } else {
        curatedIndexById.set(matched.id, merged.length);
        merged.push(candidate);
      }
      continue;
    }

    const inferred = inferTagsFromName(poi.name);
    const isInferred = inferred.labels.length > 0;
    const item = {
      id: dedupKey,
      name: poi.name || "未命名影院",
      curated_name: "",
      district: typeof poi.adname === "string" ? poi.adname : "",
      address: typeof poi.address === "string" ? poi.address : "",
      lng: coords.lng,
      lat: coords.lat,
      distance_m: distanceM,
      match_type: isInferred ? "inferred" : "ordinary",
      tier_score: isInferred ? 36 : 24,
      max_area: 0,
      transit: "",
      channels: ["猫眼", "淘票票"],
      halls: [],
      categories: inferred.categories,
      inferred_labels: inferred.labels,
      tel: typeof poi.tel === "string" ? poi.tel : "",
      links: buildLinksForCinema(poi.name || "", coords.lng, coords.lat),
    };
    item.recommend_score = computeRecommendScore(item);
    merged.push(item);
  }

  // Union any curated Shanghai flagship halls within radius that fell beyond Amap's 200-item cap
  for (const prem of premiumList || []) {
    if (curatedIndexById.has(prem.id)) continue;
    const distanceM = haversineMeters(originLng, originLat, prem.lng, prem.lat);
    if (distanceM > radiusMeters) continue;
    curatedIndexById.set(prem.id, merged.length);
    merged.push(buildCuratedItem(prem, null, { lng: prem.lng, lat: prem.lat }, distanceM));
  }

  return merged;
}

/**
 * Build distance-aware list from curated Shanghai premium halls (zero-Key fallback mode).
 */
export function buildOfflinePremiumList(
  premiumList,
  originLng,
  originLat,
  radiusMeters = 30000
) {
  const results = [];
  for (const prem of premiumList || []) {
    const distanceM = haversineMeters(originLng, originLat, prem.lng, prem.lat);
    if (distanceM > radiusMeters) continue;
    const categories = [...new Set((prem.halls || []).map((h) => h.category))];
    const item = {
      id: prem.id,
      name: prem.name,
      curated_name: prem.name,
      district: prem.district || "",
      address: prem.address || "",
      lng: prem.lng,
      lat: prem.lat,
      distance_m: distanceM,
      match_type: "curated",
      tier_score: prem.tier_score ?? 60,
      max_area: prem.max_area ?? 0,
      transit: prem.transit || "",
      channels: prem.channels || ["猫眼", "淘票票"],
      halls: prem.halls || [],
      categories,
      inferred_labels: [],
      tel: "",
      links: buildLinksForCinema(prem.name, prem.lng, prem.lat),
    };
    item.recommend_score = computeRecommendScore(item);
    results.push(item);
  }
  return results;
}

export function sortCinemas(list, sortBy = "recommend") {
  const copy = [...(list || [])];
  if (sortBy === "distance") {
    copy.sort((a, b) => a.distance_m - b.distance_m || b.tier_score - a.tier_score);
  } else if (sortBy === "spec") {
    copy.sort(
      (a, b) =>
        b.tier_score - a.tier_score ||
        b.max_area - a.max_area ||
        a.distance_m - b.distance_m
    );
  } else {
    copy.sort(
      (a, b) =>
        b.recommend_score - a.recommend_score ||
        a.distance_m - b.distance_m
    );
  }
  return copy;
}

export function filterCinemas(list, { category = "all", keyword = "" } = {}) {
  const kw = normalizeName(keyword);
  return (list || []).filter((item) => {
    if (category === "premium" && item.match_type !== "curated") {
      return false;
    }
    if (category === "ordinary" && item.match_type !== "ordinary") {
      return false;
    }
    if (category === "imax_laser" && !(item.categories || []).includes("imax_laser")) {
      return false;
    }
    if (category === "dolby" && !(item.categories || []).includes("dolby")) {
      return false;
    }
    if (
      category === "cinity" &&
      !(item.categories || []).some((c) => c === "cinity_led" || c === "cinity_laser")
    ) {
      return false;
    }
    if (category === "imax_digital" && !(item.categories || []).includes("imax_digital")) {
      return false;
    }

    if (kw) {
      const haystack = [
        item.name,
        item.curated_name,
        item.district,
        item.address,
        item.transit,
        ...(item.halls || []).flatMap((h) => [h.hall_name, h.format, h.highlight]),
        ...(item.inferred_labels || []),
      ]
        .map(normalizeName)
        .join(" ");
      if (!haystack.includes(kw)) return false;
    }
    return true;
  });
}
