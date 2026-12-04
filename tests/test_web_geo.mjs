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
});

test("mergeAmapWithPremium deduplicates, filters 30km radius, sorts, and filters categories", () => {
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

  const merged = mergeAmapWithPremium(pois, premiumHalls, origin.lng, origin.lat, 30000);
  assert.equal(merged.length, 3);

  const byDistance = sortCinemas(merged, "distance");
  assert.equal(byDistance[0].name, "大光明电影院");

  const byRecommend = sortCinemas(merged, "recommend");
  assert.equal(byRecommend[0].id, "huanying-darongcheng");

  assert.equal(filterCinemas(merged, { category: "premium" }).length, 1);
  assert.equal(filterCinemas(merged, { category: "imax_laser" }).length, 2);
  assert.equal(filterCinemas(merged, { category: "ordinary" }).length, 1);
  assert.equal(filterCinemas(merged, { keyword: "大融城" }).length, 1);
});

test("buildOfflinePremiumList returns all within 30km of People's Square", () => {
  const list = buildOfflinePremiumList(premiumHalls, 121.473701, 31.230416, 30000);
  assert.ok(list.length >= 24 && list.length <= 28);
  const within5km = buildOfflinePremiumList(premiumHalls, 121.473701, 31.230416, 5000);
  assert.ok(within5km.length >= 4 && within5km.length < list.length);
});
