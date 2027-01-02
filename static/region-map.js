'use strict';

const byId = id => document.getElementById(id);
const province = byId('province');
const query = byId('query');
const list = byId('regions');
const detail = byId('detail');
const text = (tag, value) => {
    const el = document.createElement(tag);
    el.textContent = value;
    return el;
};
const label = p => p.province === p.district ? p.province : p.province + ' ' + p.district;
const compact = s => s.replace(/\s+/g, '');

async function loadGeo(file) {
    const response = await fetch('geo/' + file + '.geojson');
    if (!response.ok) throw new Error('map data unavailable');
    return response.json();
}

async function initialize() {
    const [land, regions] = await Promise.all([loadGeo('land'), loadGeo('regions')]);
    const map = L.map('map', {zoomSnap: 0.25, maxZoom: 14, minZoom: 4,
        zoomAnimation: false, attributionControl: false});
    L.geoJSON(land, {interactive: false, style: f => ({
        color: '#a4bbc5', weight: 1, fillOpacity: 1,
        fillColor: f.properties.id === '410' ? '#fafcf9' : '#e8eeec'
    })}).addTo(map);
    const group = L.featureGroup().addTo(map);
    const all = regions.features.sort((a,b) => label(a.properties).localeCompare(label(b.properties), 'ko'));
    const pointsOnly = all.every(f => f.geometry.type === 'Point');
    byId('mode').textContent = pointsOnly ? '기상청 대표지점 · 행정경계 미적용' : '시·군·구 경계';
    for (const name of new Set(all.map(f => f.properties.province))) {
        province.add(new Option(name, name));
    }
    const partnerFirst = document.documentElement.hasAttribute('data-partners-first');
    const toggle = byId('openPartners');
    const filters = byId('filters');
    const search = byId('partnerSearch');
    const picker = byId('partner');
    const notice = byId('notice');
    let partners = [];
    let scope = null;

    function applyScope() {
        const partner = partners.find(p => p.id === picker.value);
        if (partnerFirst && partner) {
            try { sessionStorage.setItem('lastExample', partner.id); } catch {}
        }
        scope = partner ? new Set(partner.codes) : null;
        notice.textContent = partner ? partner.name + ' · 관할 ' + scope.size + '개 지역' : '전국 시·군·구';
        const districts = all.filter(f => !scope || scope.has(f.properties.code));
        province.replaceChildren(new Option(scope ? '관할 시도 전체' : '전국 시도',''));
        for (const name of new Set(districts.map(f=>f.properties.province))) province.add(new Option(name,name));
        province.value = query.value = '';
        update();
    }

    function filterPartners() {
        const term = compact(search.value).toLowerCase();
        const matches = partners.filter(p => [p.name,p.id].some(s => compact(s).toLowerCase().includes(term)));
        picker.replaceChildren(new Option(matches.length ? '협력사 선택 ('+matches.length+')' : '검색 결과 없음', ''));
        for (const p of matches) picker.add(new Option(p.name+' · '+p.id, p.id));
        if (term && matches.length === 1) picker.selectedIndex = 1;
        applyScope();
    }

    function closePartners() {
        partners = [];
        picker.replaceChildren();
        search.value = '';
        filters.hidden = true;
        toggle.setAttribute('aria-expanded','false');
        toggle.textContent = '협력사별 조회';
        applyScope();
    }

    toggle.onclick = async () => {
        if (!filters.hidden) return closePartners();
        byId('reset').disabled = true;
        toggle.disabled = true;
        notice.textContent = '협력사 불러오는 중…';
        try {
            const response = await fetch('/api/partners', {cache:'no-store'});
            const data = await response.json();
            if (!response.ok) {
                notice.textContent = response.status === 401 ? '로그인이 필요합니다.' :
                    data.error === 'disabled' ? '협력사 조회 설정이 필요합니다.' : '관할 자료를 확인해 주세요.';
                return;
            }
            const codes = new Set(all.map(f => f.properties.code));
            if (!data.length || !data.every(p => p.codes.length && p.codes.every(c => codes.has(c)))) throw Error();
            partners = data.sort((a,b) => a.name.localeCompare(b.name,'ko'));
            filters.hidden = false;
            toggle.setAttribute('aria-expanded','true');
            toggle.textContent = '협력사 조회 닫기';
            filterPartners();
            if (partnerFirst) {
                let last;
                try { last = sessionStorage.getItem('lastExample'); } catch {}
                picker.value = partners.find(p=>p.id===last)?.id || partners[0].id;
                applyScope();
            }
        } catch {
            notice.textContent = '협력사 자료를 불러올 수 없습니다. 다시 시도해 주세요.';
        } finally {
            byId('reset').disabled = false;
            toggle.disabled = false;
        }
    };
    search.oninput = filterPartners;
    picker.onchange = applyScope;

    const weather = byId('weather');
    const hour = byId('hour');
    const progress = byId('progress');
    let day = 0, focusRegion, controller, at;
    let targets = [];
    const records = new Map();

    function setDay(next) {
        day = next;
        byId('today').setAttribute('aria-pressed', day === 0);
        byId('tomorrow').setAttribute('aria-pressed', day === 1);
        hour.replaceChildren();
        if (!day) hour.add(new Option('최근 실황', 'now'));
        for (let h = day ? 0 : Number(at.slice(11,13)) + 1; h < 24; h++) {
            hour.add(new Option((day ? '내일 ' : '오늘 ') + h + '시 예보', h));
        }
        if (day) hour.value = '9';
        renderWeather();
    }
    byId('today').onclick = () => setDay(0);
    byId('tomorrow').onclick = () => setDay(1);
    hour.onchange = compare;
    byId('refresh').onclick = loadWeather;

    function compare() {
        const stamp = hour.value === 'now' ? null : forecastKey(at,day,hour.value);
        byId('compareTitle').textContent = '지역 비교 · ' + targets.length + '개';
        const rows = document.createDocumentFragment();
        for (const p of targets) {
            const data = records.get(p.code);
            const row = document.createElement('tr');
            if (p === focusRegion) row.className = 'active';
            const button = text('button',label(p));
            button.onclick = () => {
                choose(p.code,false);
                weather.scrollIntoView({block:'start'});
            };
            const name = row.insertCell();
            name.append(button);
            const status = sourceSummary(data);
            if (status !== '정상') name.append(text('small',status));
            for (const value of reading(data,stamp)) row.insertCell().textContent = value ?? '—';
            rows.append(row);
        }
        byId('comparison').replaceChildren(rows);
        for (const card of byId('hours').querySelectorAll('button')) {
            card.setAttribute('aria-pressed',card.value === hour.value);
        }
    }
    function renderWeather() {
        if (!focusRegion) return;
        const data = records.get(focusRegion.code);
        byId('timestamps').textContent = '한국시간 · ' + sourceSummary(data,true);
        byId('wxTitle').textContent = label(focusRegion);
        const [sky,temp,,rain,,wind] = reading(data,null);
        byId('now').replaceChildren(text('strong','최근 실황'),text('span',sky ?? '—'),
            text('span',measure(temp,'°C')),text('span','강수 '+measure(rain,' mm')),
            text('span','풍속 '+measure(wind,' m/s')));
        const cards = byId('hours');
        cards.replaceChildren();
        for (const option of hour.options) {
            if (option.value === 'now') continue;
            const [condition,t,p,r,s,w] = reading(data,forecastKey(at,day,option.value));
            const card = text('button',option.value+'시');
            card.value = option.value;
            card.append(text('strong',(condition ?? '—')+' '+measure(t,'°C')),
                text('small','강수확률 '+measure(p,'%')),text('small','강수 '+measure(r,' mm')),
                text('small','적설 '+measure(s,' cm')),text('small','풍속 '+measure(w,' m/s')));
            card.onclick = () => { hour.value = card.value; compare(); };
            cards.append(card);
        }
        if (!cards.childElementCount) cards.textContent = '오늘 남은 예보가 없습니다. 내일을 선택해 주세요.';
        compare();
    }
    async function loadWeather() {
        controller?.abort();
        controller = new AbortController();
        const signal = controller.signal;
        records.clear();
        at = new Date(Date.now()+9*3600000).toISOString();
        setDay(0);
        let failed = 0;
        for (let i=0; i<targets.length; i+=3) {
            progress.textContent = '기상청 조회 중 · '+i+' / '+targets.length;
            const codes = targets.slice(i,i+3).map(p => p.code);
            try {
                const response = await fetch('/api/region-weather', {
                    method:'POST', headers:{'Content-Type':'application/json'},
                    body:JSON.stringify(codes),signal
                });
                const result = await response.json();
                if (signal.aborted) return;
                if (result.error === 'configuration') {
                    progress.textContent = '서버에 기상청 인증키 설정이 필요합니다.';
                    return;
                }
                if (!response.ok) throw Error();
                if (i === 0 && result.at.slice(0,13) !== at.slice(0,13)) {
                    at = result.at;
                    setDay(0);
                }
                for (const code of codes) {
                    const record = result.regions[code];
                    if (Object.values(record.sources).every(s => s.status === 'error')) failed++;
                    records.set(code,record);
                }
                if (records.has(focusRegion.code) && codes.includes(focusRegion.code)) renderWeather();
                else compare();
            } catch {
                if (signal.aborted) return;
                failed += codes.length;
            }
        }
        const partial = [...records.values()].filter(d=>Object.values(d.sources).some(s=>s.status !== 'fresh')).length;
        progress.textContent = failed ? failed+'개 지역 수신 실패 · 잠시 후 새로고침해 주세요.' :
            partial ? '일부 누락·지연 또는 오류 · '+partial+'개 지역' : '전체 자료 정상 · '+targets.length+'개 지역';
    }
    function showWeather(p) {
        focusRegion = p;
        weather.hidden = !p;
        if (!p) {
            controller?.abort();
            targets = [];
            records.clear();
            byId('comparison').replaceChildren();
            return;
        }
        const link = text('a','기상정보 · 지역 비교 보기 ↓');
        link.href = '#weather';
        detail.append(link);
        // Never fetch nationwide weather just because a single point was selected.
        const next = scope ? Array.from(entries.values(), e => e.p) : [p];
        if (targets.length === next.length && next.every((v,i) => targets[i] === v)) {
            renderWeather();
        } else {
            targets = next;
            loadWeather();
        }
    }
    let selected;
    const entries = new Map();
    const colors = ['#c95900','#d51536','#7c26bc'];
    colors[-1] = '#947000';
    let warningData;
    const byDistrict = new Map();
    function paintWarnings() {
        const data = warningData;
        const impacted = new Set();
        for (const {p,layer,button} of entries.values()) {
            const hits = byDistrict.get(p.code) || [];
            layer.alertColor = hits.length ? colors[hits[0].level] : null;
            style(layer, selected?.layer === layer);
            button.querySelector('.alert')?.remove();
            if (hits.length) {
                const badge = text('strong',hits.map(h=>h.title).join(' · '));
                badge.className = 'alert';
                badge.style.color = layer.alertColor;
                button.append(badge);
                impacted.add(label(p));
            }
        }
        const impact = byId('warnImpact');
        impact.replaceChildren();
        if (!data?.available) return;
        const names = partners.filter(p=>p.codes.some(c=>byDistrict.has(c))).map(p=>p.name);
        if (!data.alerts.length || data.unmatched || data.alerts.some(h=>!h.codes.length)) impact.append(text('div','지역별 대조가 제한됩니다. 전국 원문을 확인하세요.'));
        if (scope) impact.append(text('div','선택 권역 영향 후보 · '+impacted.size+'개 지역'));
        else if (partners.length) impact.append(text('div','전국 영향 후보 협력사 · '+(names.join(', ') || '일치 자료 없음')));
        if (impacted.size) impact.append(text('div','조회 범위 내 영향 후보 · '+[...impacted].join(', ')));
        for (const hit of data.alerts) {
            if (!hit.codes.some(c=>entries.has(c))) continue;
            const item = text('div',hit.area+' '+hit.title+(hit.expected != null ? ' · 예상 '+hit.expected : ' · 발효 '+hit.effective.slice(5,16).replace('T',' ')));
            item.style.color = colors[hit.level];
            impact.append(item);
        }
    }
    async function refreshWarnings() {
        const state = byId('warnState');
        const content = byId('warnText');
        try {
            const response = await fetch('/api/warnings',{cache:'no-store'});
            if (!response.ok) throw Error();
            const data = await response.json();
            warningData = data;
            byDistrict.clear();
            const stamp = t => t ? String(t).replace(/^(....)(..)(..)(..)(..)$/, '$1-$2-$3 $4:$5') : '미확인';
            state.textContent = (data.available ? '전국 현황 수신' : '지역별 확인 불가') +
                ' · 조회 '+data.checked.slice(5,16).replace('T',' ')+' KST'+(data.missing.length?' · 일부 자료 수신 실패':'');
            const titles = {getPwnStatus:'현황',getPwnCd:'구역코드',getWthrPwn:'예비특보'};
            const notes = {ok:'수신',empty:'자료 없음',network:'연결 실패',format:'형식 오류',
                wrong_page:'페이지 번호 불일치',repeat_page:'페이지 중복',wrong_day:'조회 날짜 불일치',
                count_changed:'조회 중 총건수 변경',count_exceeded:'총건수 초과',page_limit:'조회 페이지 한도 도달',
                time_limit:'조회 시간 초과'};
            byId('checks').textContent = Object.entries(data.checks || {}).map(([k,v]) =>
                titles[k]+' '+(notes[v] || '오류 '+v)).join(' · ');
            if (data.countNotes?.length) {
                const notes = data.countNotes.map(n => n.day.slice(4)+' '+n.reported+'/'+n.received+'/'+n.unique);
                byId('checks').textContent += ' · 구역코드 건수 차이 (표기/수신/중복 제외) '+notes.join(', ');
            }
            const commands = {1:'발표',2:'해제',3:'연장',6:'정정',7:'변경발표',8:'변경해제'};
            content.replaceChildren(text('strong','발표 '+stamp(data.issued)+' · 기준 '+stamp(data.effective)),
                text('p',data.bulletin || '특보 현황 미수신'),
                text('strong','예비특보 현황'),text('p',data.preliminary || '확인 불가'),
                text('strong','별도 예비특보 발표 이력 · '+stamp(data.previewAt)),
                text('p',data.preview || '자료 없음'),
                text('strong','최근 발표 이력 (최대 50건)'));
            for (const h of data.history) content.append(text('div',h.issued.slice(5,16).replace('T',' ')+' '+h.area+' '+h.kind+' '+commands[h.command]+' · 적용 '+h.effective.slice(5,16).replace('T',' ')));
            if (data.available) {
                for (const h of data.alerts.sort((a,b)=>b.level-a.level)) {
                    for (const c of h.codes) {
                        if (!byDistrict.has(c)) byDistrict.set(c,[]);
                        byDistrict.get(c).push(h);
                    }
                }
            }
        } catch {
            byId('checks').textContent = '';
            warningData = null;
            byDistrict.clear();
            state.textContent = '수신 실패 · 지역별 확인 불가';
            content.textContent = '특보 자료를 불러오지 못했습니다.';
        }
        paintWarnings();
        setTimeout(refreshWarnings,300000);
    }
    function style(layer, active) {
        layer.setStyle({color: layer.alertColor || (active ? '#b83c10' : '#1475c4'), weight: active ? 3 : 1.5,
                        fillOpacity: pointsOnly ? 0.79 : active ? 0.4 : 0.17});
        if (pointsOnly) layer.setRadius(active ? 9 : layer.alertColor ? 7 : 4);
    }
    function choose(code, fromMap) {
        if (selected) {
            style(selected.layer, false);
            selected.button.setAttribute('aria-pressed', 'false');
        }
        selected = entries.get(code);
        const {p, layer, button} = selected;
        style(layer, true);
        layer.bringToFront();
        button.setAttribute('aria-pressed', 'true');
        if (fromMap) {
            list.scrollTop = button.offsetTop - list.firstElementChild.offsetTop - list.clientHeight / 2;
        } else if (pointsOnly) {
            map.setView(layer.getLatLng(), 11, {animate: false});
        } else {
            map.fitBounds(layer.getBounds(), {padding:[25,25], animate:false});
        }
        detail.replaceChildren(text('strong', label(p)),
            text('span', '행정구역 코드 ' + p.code + ' · 기상 격자 (' + p.nx + ', ' + p.ny + ')'));
        showWeather(p);
    }
    function update() {
        selected = null;
        entries.clear();
        group.clearLayers();
        list.replaceChildren();
        const term = compact(query.value);
        for (const feature of all) {
            const p = feature.properties;
            if (scope && !scope.has(p.code)) continue;
            if (province.value && p.province !== province.value) continue;
            if (!compact(label(p)).includes(term) && !p.code.includes(term)) continue;
            const layer = L.GeoJSON.geometryToLayer(feature, {
                pointToLayer: (_, position) => L.circleMarker(position)
            });
            style(layer, false);
            layer.bindTooltip(text('span', label(p)));
            layer.on('click', () => choose(p.code, true));
            group.addLayer(layer);
            const button = document.createElement('button');
            button.setAttribute('aria-pressed','false');
            button.append(text('span', label(p)), text('small', p.code));
            button.onclick = () => choose(p.code, false);
            list.append(button);
            entries.set(p.code, {p, layer, button});
        }
        list.scrollTop = 0;
        byId('count').textContent = entries.size + '개 지역 / ' + (scope ? '관할 ' + scope.size : '전체 ' + all.length) + '개';
        detail.textContent = entries.size ? '지도 또는 목록에서 지역을 선택하면 행정구역 코드와 기상 격자를 확인할 수 있습니다.' : '검색 결과가 없습니다.';
        paintWarnings();
        showWeather(scope || entries.size === 1 ? entries.values().next().value?.p : null);
        if (entries.size) map.fitBounds(group.getBounds(), {padding:[22,22], maxZoom:11, animate:false});
    }
    query.oninput = province.onchange = update;
    byId('reset').onclick = closePartners;
    update();
    refreshWarnings();
    if (partnerFirst) toggle.click();
    new ResizeObserver(() => {
        map.invalidateSize();
        if (!selected && entries.size) map.fitBounds(group.getBounds(), {padding:[22,22], maxZoom:11, animate:false});
    }).observe(byId('map'));
}

initialize().catch(() => { detail.textContent = '지도 자료를 불러오지 못했습니다. 새로고침해 주세요.'; });
