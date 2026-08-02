let allWeatherData = [];
let currentDay = 'today';

const DAY_SUBTITLES = {
    today: '오늘 날씨 예보 기반 거점별 안전 현황',
    tomorrow: '내일 날씨 예보 기반 거점별 안전 현황',
};

const TEAMS = [
    { name: '수도권서부팀', locations: ['파주 물류', '부천 물류', '남양주 물류', '인천 물류'] },
    { name: '수도권동부팀', locations: ['진위 물류', '군포 물류', '이천 물류', '원주 물류', '강릉 물류'] },
    { name: '지방권서부팀', locations: ['대전 물류', '광주 물류', '전주 물류', '진천 물류', '아산 물류', '순천 물류', '목포 물류'] },
    { name: '지방권중부팀', locations: ['대구 물류', '안동 물류', '경주 물류'] },
    { name: '지방권동부팀', locations: ['부산 물류', '창원 물류', '진주 물류', '제주 물류'] },
];

// API 호출 함수
async function fetchWeatherData(url) {
    const loading = document.getElementById('loadingSpinner');
    const loadingText = document.getElementById('loadingText');
    const error = document.getElementById('errorMessage');
    const container = document.getElementById('weatherContainer');

    if (loadingText) loadingText.textContent = '데이터를 불러오는 중...';
    loading.style.display = 'block';
    error.classList.remove('show');
    container.innerHTML = '';

    try {
        const response = await fetch(url);

        if (!response.ok) {
            const data = await response.json();
            throw new Error(data.error || `HTTP Error: ${response.status}`);
        }

        const data = await response.json();
        return data;
    } catch (err) {
        showError(err.message);
        return null;
    } finally {
        loading.style.display = 'none';
    }
}

// 서버가 아직 데이터를 수집 중일 때 재조회할 간격/최대 횟수
const POLL_INTERVAL_MS = 3000;
const MAX_POLL_ATTEMPTS = 10;

// 모든 날씨 데이터 로드
async function loadAllWeather(attempt = 0) {
    const data = await fetchWeatherData(`/api/weather/all?day=${currentDay}`);

    if (!data || !data.success) {
        return;
    }

    if (data.status === 'loading') {
        if (attempt >= MAX_POLL_ATTEMPTS) {
            showError('데이터 수집이 지연되고 있습니다. 잠시 후 다시 시도해주세요.');
            return;
        }
        const loadingText = document.getElementById('loadingText');
        if (loadingText) loadingText.textContent = '기상 데이터를 수집하고 있습니다. 잠시만 기다려주세요...';
        setTimeout(() => loadAllWeather(attempt + 1), POLL_INTERVAL_MS);
        return;
    }

    allWeatherData = data.data;
    displayWeatherCards(allWeatherData);
}

// 특정 거점 검색
async function searchLocation() {
    const searchInput = document.getElementById('searchInput');
    const locationName = searchInput.value.trim();

    if (!locationName) {
        showError('거점 이름을 입력해주세요');
        return;
    }

    const data = await fetchWeatherData(`/api/weather/${encodeURIComponent(locationName)}?day=${currentDay}`);

    if (data && data.success) {
        displayWeatherCards([data.data]);
    }
}

// 오늘/내일 탭 전환
function switchDay(day) {
    if (day === currentDay) return;
    currentDay = day;

    document.querySelectorAll('.day-tab').forEach(tab => {
        tab.classList.toggle('active', tab.dataset.day === day);
    });
    document.getElementById('subtitleText').textContent = DAY_SUBTITLES[day];
    document.getElementById('searchInput').value = '';
    document.getElementById('filterClear').checked = false;
    document.getElementById('filterRain').checked = false;

    loadAllWeather();
}

// 엔터키로 검색
document.getElementById('searchInput').addEventListener('keypress', (e) => {
    if (e.key === 'Enter') {
        searchLocation();
    }
});

// 날씨 카드 표시 (팀별 그룹핑)
function displayWeatherCards(weatherData) {
    const container = document.getElementById('weatherContainer');

    if (!weatherData || weatherData.length === 0) {
        container.innerHTML = '<p class="no-data">검색 결과가 없습니다</p>';
        return;
    }

    const dataByName = {};
    weatherData.forEach(item => {
        const name = item.location?.name;
        if (name) dataByName[name] = item;
    });

    // 팀별로 데이터가 있는 경우 팀 섹션으로 표시
    const hasTeamData = TEAMS.some(team =>
        team.locations.some(loc => dataByName[loc])
    );

    if (hasTeamData) {
        container.innerHTML = TEAMS.map(team => {
            const teamItems = team.locations
                .map(loc => dataByName[loc])
                .filter(Boolean);

            if (teamItems.length === 0) return '';

            return `
                <div class="team-section">
                    <h2 class="team-title">${team.name}</h2>
                    <div class="team-cards">
                        ${teamItems.map(item => createWeatherCard(item)).join('')}
                    </div>
                </div>
            `;
        }).join('');
    } else {
        container.innerHTML = weatherData.map(item => createWeatherCard(item)).join('');
    }
}

// 날씨 카드 생성
function createWeatherCard(item) {
    const location = item.location || {};
    const weather = item.weather || {};
    const condition = weather.condition || '정보 없음';
    const precipitation = weather.precipitation ?? 0;
    const pop = weather.pop ?? 0;
    const humidity = weather.humidity;
    const windSpeed = weather.wind_speed;
    const rawData = item.raw_data || {};

    const maxTemp = rawData.max_temp != null ? rawData.max_temp : null;
    const minTemp = rawData.min_temp != null ? rawData.min_temp : null;
    const maxPerceived = rawData.max_perceived != null ? rawData.max_perceived : null;
    const minPerceived = rawData.min_perceived != null ? rawData.min_perceived : null;

    const statusClass = getStatusClass(condition);
    const statusText = getStatusText(condition);

    const maxTempDisplay = maxTemp != null ? maxTemp : 'N/A';
    const minTempDisplay = minTemp != null ? minTemp : 'N/A';

    let perceivedHtml = '';
    if (maxPerceived != null) {
        perceivedHtml = `
            <div class="weather-info-row">
                <span class="weather-label">체감 최고</span>
                <span class="weather-value perceived-hot">${maxPerceived}°</span>
            </div>`;
    } else if (minPerceived != null) {
        perceivedHtml = `
            <div class="weather-info-row">
                <span class="weather-label">체감 최저</span>
                <span class="weather-value perceived-cold">${minPerceived}°</span>
            </div>`;
    }

    const precipText = precipitation > 0
        ? `${precipitation}mm`
        : '없음';
    const popText = pop > 0 ? ` (확률 ${pop}%)` : '';

    const humidityHtml = (humidity != null && humidity !== 'N/A') ? `
        <div class="weather-info-row">
            <span class="weather-label">습도</span>
            <span class="weather-value">${humidity}%</span>
        </div>` : '';

    const windHtml = (windSpeed != null && windSpeed !== 'N/A') ? `
        <div class="weather-info-row">
            <span class="weather-label">평균 풍속</span>
            <span class="weather-value">${windSpeed}m/s</span>
        </div>` : '';

    return `
        <div class="weather-card">
            <div class="card-header">
                <div class="location-name">${location.name || '알 수 없는 거점'}</div>
                <div class="weather-status status-${statusClass}">${statusText}</div>
            </div>

            <div class="temp-section">
                <div class="temp-block">
                    <span class="temp-label">최고</span>
                    <span class="temp-value temp-max">${maxTempDisplay}<span class="temp-deg">°</span></span>
                </div>
                <div class="temp-block">
                    <span class="temp-label">최저</span>
                    <span class="temp-value temp-min">${minTempDisplay}<span class="temp-deg">°</span></span>
                </div>
            </div>
            <div class="weather-condition">${condition}</div>

            <div class="weather-info">
                <div class="weather-info-row">
                    <span class="weather-label">강수량</span>
                    <span class="weather-value">${precipText}${popText}</span>
                </div>
                ${humidityHtml}
                ${windHtml}
                ${perceivedHtml}
                ${rawData.alerts && rawData.alerts.length > 0 ? `
                <div class="weather-alerts">
                    ${rawData.alerts.map(alert => `<div class="alert-item">${alert}</div>`).join('')}
                </div>
                ` : ''}
            </div>
        </div>
    `;
}

// 상태 클래스 결정
function getStatusClass(condition) {
    if (condition.includes('맑')) return 'clear';
    if (condition.includes('눈')) return 'snow';
    if (condition.includes('비') || condition.includes('강수')) return 'rain';
    return 'cloud';
}

// 상태 텍스트 결정
function getStatusText(condition) {
    if (condition.includes('맑')) return '맑음';
    if (condition.includes('눈')) return '눈';
    if (condition.includes('비') || condition.includes('강수')) return '강수';
    return '흐림';
}

// 필터 적용
function applyFilters() {
    if (!allWeatherData || allWeatherData.length === 0) {
        return;
    }

    const filterClear = document.getElementById('filterClear').checked;
    const filterRain = document.getElementById('filterRain').checked;

    let filtered = allWeatherData;

    if (filterClear) {
        filtered = filtered.filter(item => {
            const condition = item.weather?.condition || '';
            return condition.includes('맑') || condition.includes('맑음');
        });
    }

    if (filterRain) {
        filtered = filtered.filter(item => {
            const condition = item.weather?.condition || '';
            return condition.includes('비') || condition.includes('강수');
        });
    }

    displayWeatherCards(filtered);
}

// 에러 메시지 표시
function showError(message) {
    const error = document.getElementById('errorMessage');
    error.textContent = message;
    error.classList.add('show');
}

// 페이지 로드 시 자동으로 모든 날씨 정보 불러오기
document.addEventListener('DOMContentLoaded', () => {
    console.log('날씨 정보 앱 로드됨');
    loadAllWeather();
});
