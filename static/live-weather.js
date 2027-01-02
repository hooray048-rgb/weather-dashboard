'use strict';

function forecastKey(at, day, hour) {
    const date = new Date(at.slice(0,10) + 'T00:00:00Z');
    date.setUTCDate(date.getUTCDate() + day);
    return date.toISOString().slice(0,10) + 'T' + String(hour).padStart(2,'0') + ':00:00+09:00';
}

function reading(data, stamp) {
    const get = key => stamp ? data?.hourly?.[stamp]?.[key]?.value : data?.observation?.[key];
    const type = get('PTY');
    const sky = type === 0 ? (stamp ? ({1:'맑음',3:'구름많음',4:'흐림'})[get('SKY')] : '강수 없음') :
        ({1:'비',2:'비·눈',3:'눈',4:'소나기',5:'빗방울',6:'빗방울·눈날림',7:'눈날림'})[type];
    return [sky,get('TMP'),stamp ? get('POP') : null,get(stamp ? 'PCP' : 'RN1'),
        stamp ? get('SNO') : null,get('WSD')];
}

function measure(value, unit) {
    return value == null ? '—' : typeof value === 'number' ? value + unit : value;
}

function sourceSummary(data, full = false) {
    if (!data) return '미수신';
    const labels = {getUltraSrtNcst:'실황',getUltraSrtFcst:'초단기',getVilageFcst:'단기'};
    const states = {fresh:'정상',partial:'일부 누락',stale:'이전 회차',error:'수신 실패'};
    const time = s => s?.slice(5,16).replace('T',' ') || '—';
    return Object.entries(data.sources).map(([key,s]) => {
        const state = (states[s.status] || '확인 필요') + (s.error ? ' ['+s.error+']' : '');
        if (!full) return s.status === 'fresh' ? '' : labels[key]+' '+state;
        const basis = s.response_times?.length ? s.response_times.map(time).join(', ') : time(s.issued_at);
        return labels[key]+' '+state+' (기준 '+basis+' / 갱신 '+time(s.fetched_at)+')';
    }).filter(Boolean).join(' · ') || '정상';
}
if (typeof module !== 'undefined') module.exports = {forecastKey, reading, measure, sourceSummary};
