import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  buildOfflinePremiumList,
  filterCinemas,
  formatDistance,
  haversineMeters,
  matchPremiumCinema,
  mergeAmapWithPremium,
  sortCinemas,
  wgs84ToGcj02,
} from "../docs/geo.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const HALLS_PATH = path.resolve(__dirname, "../docs/data/shanghai_halls.json");
const premiumHalls = JSON.parse(fs.readFileSync(HALLS_PATH, "utf-8"));

test("shanghai_halls.json contains 28 valid Shanghai cinemas", () => {
  assert.equal(premiumHalls.length, 28);
  const seenIds = new Set();
  for (const c of premiumHalls) {
    assert.ok(c.id && !seenIds.has(c.id), `duplicate or empty id: ${c.id}`);
    seenIds.add(c.id);
    assert.ok(c.name && c.district && c.address);
    assert.ok(c.lng > 120.8 && c.lng < 122.2, `lng out of Shanghai range: ${c.name}`);
    assert.ok(c.lat > 30.6 && c.lat < 31.9, `lat out of Shanghai range: ${c.name}`);
    assert.ok(Array.isArray(c.halls) && c.halls.length >= 1);
    for (const h of c.halls) {
      assert.ok(
        ["imax_laser", "imax_digital", "dolby", "cinity_led", "cinity_laser"].includes(h.category),
        `unexpected category: ${h.category}`
      );
      assert.ok(h.hall_name && h.format && h.screen_size && h.golden_seats);
    }
  }
});

test("wgs84ToGcj02 shifts Shanghai GPS eastward/southward slightly and passes foreign coords", () => {
  const gcj = wgs84ToGcj02(121.4737, 31.2304);
  assert.ok(gcj.lng > 121.4737 && gcj.lng < 121.49);
  assert.ok(gcj.lat < 31.2304 && gcj.lat > 31.22);

  const foreign = wgs84ToGcj02(-74.006, 40.7128);
  assert.deepEqual(foreign, { lng: -74.006, lat: 40.7128 });
});

test("haversineMeters and formatDistance compute realistic Shanghai distances", () => {
  // People's Square to Lujiazui (~2.7km)
  const d = haversineMeters(121.473701, 31.230416, 121.499763, 31.23958);
  assert.ok(d > 2400 && d < 3100, `unexpected distance: ${d}`);
  assert.equal(formatDistance(849.6), "850 m");
  assert.equal(formatDistance(3420), "3.4 km");
});

test("matchPremiumCinema accurately matches Amap POIs and avoids false positives", () => {
  const m1 = matchPremiumCinema(
    {
      name: "寰映影城(静安大融城激光IMAX店)",
      address: "沪太路1111弄10号大融城1号楼3层",
      location: "121.4266,31.2799",
    },
    premiumHalls
  );
  assert.equal(m1?.id, "huanying-darongcheng");

  const m2 = matchPremiumCinema(
    {
      name: "上海影城",
      address: "新华路160号",
      location: "121.4297,31.2025",
    },
    premiumHalls
  );
  assert.equal(m2?.id, "shanghai-film-art-center");

  const m3 = matchPremiumCinema(
    {
      name: "万达影城(五角场万达广场店)",
      address: "国宾路58号万达广场B栋3楼",
      location: "121.5129,31.3009",
    },
    premiumHalls
  );
  assert.equal(m3?.id, "wanda-wujiaochang");

  const m4 = matchPremiumCinema(
    {
      name: "百丽宫影城(环贸iapm店)",
      address: "淮海中路999号",
      location: "121.4581,31.2154",
    },
    premiumHalls
  );
  assert.equal(m4?.id, "palace-iapm");

  // Unrelated ordinary cinema near People's Square should NOT match any flagship hall
  const ordinary = matchPremiumCinema(
    {
      name: "大光明电影院",
      address: "南京西路216号",
      location: "121.4728,31.2321",
    },
    premiumHalls
  );
  assert.equal(ordinary, null);

  // Different brands in the same landmark mall MUST NOT cross-match
  assert.equal(
    matchPremiumCinema(
      {
        name: "苏宁影城(上海五角场店)",
        address: "邯郸路585号",
        location: "121.5129,31.3008",
      },
      premiumHalls
    ),
    null
  );
  assert.equal(
    matchPremiumCinema(
      {
        name: "江南故事影院(白玉兰广场店)",
        address: "东长治路588号",
        location: "121.4979,31.2493",
      },
      premiumHalls
    ),
    null
  );

  // Brand synonym match: palace -> 百丽宫
  assert.equal(
    matchPremiumCinema(
      {
        name: "palace(环贸iapm商场店)",
        address: "淮海中路999号",
        location: "121.4581,31.2154",
      },
      premiumHalls
    )?.id,
    "palace-iapm"
  );
});

test("mergeAmapWithPremium deduplicates, filters noise, unions flagships, sorts, and filters", () => {
  const origin = { lng: 121.473701, lat: 31.230416 }; // People's Square
  const pois = [
    {
      id: "poi_1",
      name: "大光明电影院",
      adname: "黄浦区",
      address: "南京西路216号",
      location: "121.4728,31.2321",
      tel: "021-63274260",
    },
    {
      id: "poi_1", // duplicate POI id
      name: "大光明电影院",
      adname: "黄浦区",
      address: "南京西路216号",
      location: "121.4728,31.2321",
    },
    {
      id: "poi_2",
      name: "寰映影城(静安大融城店)",
      adname: "静安区",
      address: [], // Amap sometimes returns empty array instead of string
      location: "121.4265,31.2798",
      tel: [],
    },
    {
      id: "poi_palace_en",
      name: "palace(环贸iapm商场店)",
      adname: "徐汇区",
      address: "淮海中路999号",
      location: "121.4581,31.2154",
    },
    {
      id: "poi_palace_zh",
      name: "百丽宫影城(上海环贸店)",
      adname: "徐汇区",
      address: "淮海中路999号",
      location: "121.4581,31.2154",
    },
    {
      id: "poi_imax_subhall",
      name: "imax(环贸iapm商场店)",
      adname: "徐汇区",
      address: "淮海中路999号",
      location: "121.4581,31.2154",
    },
    {
      id: "poi_noise_private",
      name: "某私人影院(人民广场店)",
      adname: "黄浦区",
      address: "南京东路1号",
      location: "121.4740,31.2310",
    },
    {
      id: "poi_noise_public",
      name: "金岛大厦公益电影放映点",
      adname: "杨浦区",
      address: "国宾路",
      location: "121.5128,31.3008",
    },
    {
      id: "poi_noise_appliance",
      name: "博世家电(新世界店)",
      adname: "黄浦区",
      address: "南京西路2-68号",
      location: "121.4730,31.2350",
    },
    {
      id: "poi_3",
      name: "崇明某远郊影院",
      adname: "崇明区",
      address: "崇明岛",
      location: "121.4000,31.6200", // > 43km away
    },
    {
      id: "poi_4",
      name: "某新兴激光IMAX影城",
      adname: "浦东新区",
      address: "浦东大道100号",
      location: "121.5200,31.2450",
    },
  ];

  const merged = mergeAmapWithPremium(pois, premiumHalls, origin.lng, origin.lat, 5000);
  // Within 5km of People's Square: 大光明 (ordinary), 环贸iapm (deduplicated to Chinese name),
  // plus remaining curated flagships within 5km (正大乐 2.6km, 寰映太阳宫 4.4km, 博荟 3.8km, 来福士 4.0km)
  const palaceEntries = merged.filter((c) => c.id === "palace-iapm");
  assert.equal(palaceEntries.length, 1);
  assert.equal(palaceEntries[0].name, "百丽宫影城(上海环贸店)");
  assert.ok(
    !merged.some(
      (c) => c.name.includes("私人影院") || c.name.includes("公益电影") || c.name.includes("家电")
    )
  );
  assert.ok(!merged.some((c) => c.name.startsWith("imax(")));
  assert.ok(merged.some((c) => c.id === "zhengda-le-imax"));

  const byDistance = sortCinemas(merged, "distance");
  assert.equal(byDistance[0].name, "大光明电影院");

  const merged30 = mergeAmapWithPremium(pois, premiumHalls, origin.lng, origin.lat, 30000);
  assert.ok(merged30.some((c) => c.id === "shanghai-film-art-center"));
  const byRecommend = sortCinemas(merged30, "recommend");
  assert.equal(byRecommend[0].id, "zhengda-le-imax");
  const bySpec = sortCinemas(merged30, "spec");
  assert.equal(bySpec[0].id, "huanying-darongcheng");

  assert.ok(filterCinemas(merged30, { category: "premium" }).length >= 20);
  assert.ok(filterCinemas(merged30, { category: "imax_laser" }).some((c) => c.id === "poi_4"));
  assert.equal(filterCinemas(merged30, { category: "ordinary" }).length, 1);
  assert.equal(filterCinemas(merged30, { keyword: "沪太路1111" }).length, 1);
});

test("buildOfflinePremiumList returns all within 30km of People's Square", () => {
  const list = buildOfflinePremiumList(premiumHalls, 121.473701, 31.230416, 30000);
  assert.ok(list.length >= 24 && list.length <= 28);
  const within5km = buildOfflinePremiumList(premiumHalls, 121.473701, 31.230416, 5000);
  assert.ok(within5km.length >= 4 && within5km.length < list.length);
});
