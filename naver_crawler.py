"""
네이버 플레이스 숙소 객실 정보 크롤링
- 방법 1: GraphQL API (권장, 가장 안정적)
- 방법 2~4: HTML 파싱 (폴백용)
"""

import asyncio
import aiohttp
import re
import json

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'application/json, text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'ko-KR,ko;q=0.9',
    'Content-Type': 'application/json',
    'Origin': 'https://pcmap.place.naver.com',
    'Referer': 'https://pcmap.place.naver.com/',
}

GRAPHQL_URL = "https://pcmap-api.place.naver.com/place/graphql"

PLACE_ID = "1082253085"  # 양이주택 ID

# GraphQL 쿼리 (실제 네이버 API)
BOOKING_DETAILS_QUERY = """query bookingDetails($id: String!, $isNx: Boolean, $checkin: String, $checkout: String, $entry: String, $guest: String, $roomIds: String, $size: Int, $page: Int = 0) {
  business: placeDetail(input: {id: $id, isNx: $isNx, deviceType: "mobile"}) {
    accommodationBookingDetails(
      checkin: $checkin
      checkout: $checkout
      entry: $entry
      roomIds: $roomIds
      guest: $guest
      size: $size
      page: $page
    ) {
      roomTotal
      siteDesc
      agencyName
      images
      businessTypeId
      rooms {
        reprUrl
        resrvUrl
        drtOptionList {
          iconName
          optionName
          __typename
        }
        isBookable
        isMatching
        bookingType
        resocId
        resocName
        resocDesc
        cond2Val
        cond3Val
        subImage
        excptMsg
        minPrice
        maxPrice
        index
        discountText
        priceInfo {
          off_friday
          off_weekday
          off_weekend
          on_friday
          on_weekday
          on_weekend
          peak_friday
          peak_weekday
          peak_weekend
          __typename
        }
        isNPayUsed
        nPayRegStatusCode
        bizItemSubType
        minBookingTime
        __typename
      }
      __typename
    }
    __typename
  }
}"""


# ============================================================
# 방법 1: GraphQL API (권장)
# ============================================================
async def fetch_rooms_graphql(place_id: str) -> list:
    """GraphQL API로 객실 정보 가져오기 (가장 안정적)"""
    rooms = []
    
    payload = [{
        "operationName": "bookingDetails",
        "variables": {
            "id": place_id,
            "page": 0,
            "isNx": False,
            "size": 50
        },
        "query": BOOKING_DETAILS_QUERY
    }]
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(GRAPHQL_URL, json=payload, headers=HEADERS) as resp:
                print(f"   GraphQL 상태: {resp.status}")
                
                # 에러 응답 확인
                if resp.status != 200:
                    response_text = await resp.text()
                    print(f"   GraphQL 에러: {response_text[:300]}")
                    return rooms
                
                response_text = await resp.text()
                if resp.status == 200:
                    data = json.loads(response_text)
                    # 응답이 배열로 옴
                    if isinstance(data, list):
                        for item in data:
                            booking_details = item.get('data', {}).get('business', {}).get('accommodationBookingDetails', {})
                            if booking_details:
                                break
                    else:
                        booking_details = data.get('data', {}).get('business', {}).get('accommodationBookingDetails', {})
                    
                    for room in booking_details.get('rooms', []):
                        # 가격 문자열에서 숫자만 추출 ("30,000" -> 30000)
                        min_price_str = room.get('minPrice', '0')
                        min_price = int(min_price_str.replace(',', '')) if min_price_str else 0
                        
                        rooms.append({
                            'name': room.get('resocName', ''),
                            'description': room.get('resocDesc', ''),
                            'price': min_price,
                            'baseCapacity': int(room.get('cond2Val', 1)),
                            'maxCapacity': int(room.get('cond3Val', 1)),
                            'capacity': f"기준 {room.get('cond2Val', 1)}인 (최대 {room.get('cond3Val', 1)}인)",
                            'priceInfo': room.get('priceInfo', {}),
                            'options': [opt['optionName'] for opt in room.get('drtOptionList', [])],
                            'imageUrl': room.get('reprUrl', ''),
                            'subImages': room.get('subImage', []),
                        })
    except Exception as e:
        print(f"   GraphQL 에러: {e}")
    
    return rooms


# ============================================================
# 방법 2~4: HTML 파싱 (폴백용)
# ============================================================
def extract_instagram(html):
    """인스타그램 URL 추출"""
    pattern = r'https?://(?:www\.)?instagram\.com/[a-zA-Z0-9_.]+/?'
    matches = re.findall(pattern, html)
    return matches[0].rstrip('/') if matches else ''


def extract_all_rooms(html):
    """모든 객실 정보 추출 (resocName 패턴)"""
    rooms = []
    
    print("\n   🔍 resocName 검색:")
    resoc_matches = list(re.finditer(r'"resocName"\s*:\s*"([^"]+)"', html))
    print(f"      발견: {len(resoc_matches)}개")
    
    for match in resoc_matches:
        name = match.group(1)
        start = match.start()
        
        block_start = html.rfind('{', max(0, start - 500), start)
        block_end = start + 500
        context = html[block_start:block_end]
        
        desc_match = re.search(r'"resocDesc"\s*:\s*"([^"]*)"', context)
        desc = desc_match.group(1) if desc_match else ''
        
        base_match = re.search(r'"cond2Val"\s*:\s*"?(\d+)"?', context)
        base_cap = int(base_match.group(1)) if base_match else 1
        
        max_match = re.search(r'"cond3Val"\s*:\s*"?(\d+)"?', context)
        max_cap = int(max_match.group(1)) if max_match else base_cap
        
        price = 0
        price_patterns = [
            r'"minPrice"\s*:\s*"?([0-9,]+)"?',
            r'"price"\s*:\s*(\d+)',
            r'"roomPrice"\s*:\s*(\d+)',
        ]
        for pp in price_patterns:
            pm = re.search(pp, context)
            if pm:
                price = int(pm.group(1).replace(',', ''))
                break
        
        print(f"      - {name}: {price:,}원, 기준 {base_cap}인, 최대 {max_cap}인")
        
        rooms.append({
            'name': name,
            'description': desc,
            'price': price,
            'baseCapacity': base_cap,
            'maxCapacity': max_cap,
            'capacity': f"기준 {base_cap}인 (최대 {max_cap}인)",
        })
    
    return rooms


def find_room_data_in_script(html):
    """script 태그 내 객실 데이터 찾기"""
    rooms = []
    
    scripts = re.findall(r'<script[^>]*>(.*?)</script>', html, re.DOTALL)
    print(f"\n   🔍 script 태그 수: {len(scripts)}")
    
    for i, script in enumerate(scripts):
        if 'resocName' in script:
            print(f"      script[{i}]에서 resocName 발견!")
            
            room_pattern = r'"resocId"\s*:\s*\d+\s*,\s*"resocName"\s*:\s*"([^"]+)"\s*,\s*"resocDesc"\s*:\s*"([^"]*)"\s*,\s*"cond2Val"\s*:\s*"(\d+)"\s*,\s*"cond3Val"\s*:\s*"(\d+)"'
            matches = re.findall(room_pattern, script)
            
            print(f"      패턴 매칭: {len(matches)}개")
            
            for match in matches:
                name, desc, base_cap, max_cap = match
                rooms.append({
                    'name': name,
                    'description': desc,
                    'price': 0,
                    'baseCapacity': int(base_cap),
                    'maxCapacity': int(max_cap),
                    'capacity': f"기준 {base_cap}인 (최대 {max_cap}인)",
                })
    
    return rooms


def extract_room_list_from_html(html):
    """HTML 구조에서 객실 리스트 추출 (NWbTt 클래스)"""
    rooms = []
    
    li_pattern = r'<li[^>]*class="[^"]*NWbTt[^"]*"[^>]*>(.*?)</li>'
    li_matches = re.findall(li_pattern, html, re.DOTALL)
    
    print(f"\n   🔍 NWbTt li 태그: {len(li_matches)}개")
    
    for li in li_matches:
        name_match = re.search(r'class="fjSjb"[^>]*>([^<]+)<', li)
        name = name_match.group(1).strip() if name_match else ''
        
        price_match = re.search(r'<em>([0-9,]+)</em>', li)
        price = int(price_match.group(1).replace(',', '')) if price_match else 0
        
        cap_match = re.search(r'기준\s*(\d+)인.*?최대\s*(\d+)인', li, re.DOTALL)
        if cap_match:
            base_cap = int(cap_match.group(1))
            max_cap = int(cap_match.group(2))
        else:
            base_cap = max_cap = 0
        
        if name:
            print(f"      - {name}: {price:,}원, 기준 {base_cap}인, 최대 {max_cap}인")
            rooms.append({
                'name': name,
                'price': price,
                'baseCapacity': base_cap,
                'maxCapacity': max_cap,
                'capacity': f"기준 {base_cap}인 (최대 {max_cap}인)" if cap_match else '',
                'description': '',
            })
    
    return rooms


async def fetch_page(url):
    """페이지 가져오기"""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=HEADERS) as resp:
                print(f"   상태: {resp.status}")
                if resp.status == 200:
                    return await resp.text()
    except Exception as e:
        print(f"   에러: {e}")
    return None


# ============================================================
# 메인 함수
# ============================================================
async def get_accommodation_rooms(place_id: str) -> list:
    """
    숙소 객실 정보 가져오기
    1순위: GraphQL API
    2순위: HTML 파싱 (여러 방법 중 가장 많이 찾은 것)
    """
    
    print(f"\n{'='*60}")
    print(f"🏠 숙소 객실 정보 조회")
    print(f"   Place ID: {place_id}")
    print(f"{'='*60}")
    
    # 1. GraphQL API 시도 (권장)
    print("\n📡 방법 1: GraphQL API")
    graphql_rooms = await fetch_rooms_graphql(place_id)
    
    if graphql_rooms:
        print(f"   ✅ GraphQL 성공: {len(graphql_rooms)}개 객실")
        for room in graphql_rooms:
            print(f"      - {room['name']}: {room['price']:,}원 {room['capacity']}")
        return graphql_rooms
    
    print("   ⚠️ GraphQL 실패, HTML 파싱으로 폴백...")
    
    # 2. HTML 파싱 폴백
    all_methods = []
    
    # /home 페이지
    print("\n📄 방법 2: /home 페이지 파싱")
    home_url = f"https://pcmap.place.naver.com/accommodation/{place_id}/home"
    home_html = await fetch_page(home_url)
    
    if home_html:
        print(f"   길이: {len(home_html)}")
        home_rooms = extract_all_rooms(home_html)
        all_methods.append(("home resocName", home_rooms))
    
    await asyncio.sleep(0.5)
    
    # /room 페이지
    print("\n📄 방법 3-5: /room 페이지 파싱")
    room_url = f"https://pcmap.place.naver.com/accommodation/{place_id}/room"
    room_html = await fetch_page(room_url)
    
    if room_html:
        print(f"   길이: {len(room_html)}")
        
        room_rooms = extract_all_rooms(room_html)
        all_methods.append(("room resocName", room_rooms))
        
        script_rooms = find_room_data_in_script(room_html)
        all_methods.append(("room script", script_rooms))
        
        html_rooms = extract_room_list_from_html(room_html)
        all_methods.append(("room HTML", html_rooms))
    
    # 가장 많은 객실을 찾은 방법 선택
    if all_methods:
        best_method = max(all_methods, key=lambda x: len(x[1]))
        print(f"\n   ✅ 최적 방법: {best_method[0]} ({len(best_method[1])}개)")
        return best_method[1]
    
    print("\n   ❌ 모든 방법 실패")
    return []


async def main():
    place_id = PLACE_ID
    
    rooms = await get_accommodation_rooms(place_id)
    
    # 결과 출력
    print(f"\n{'='*60}")
    print(f"📊 최종 결과: {len(rooms)}개 객실")
    print(f"{'='*60}")
    
    for room in rooms:
        print(f"\n🛏️  {room['name']}")
        print(f"   설명: {room.get('description', '-')}")
        print(f"   인원: {room.get('capacity', '-')}")
        print(f"   가격: {room['price']:,}원")
        if room.get('options'):
            print(f"   옵션: {', '.join(room['options'])}")
        if room.get('imageUrl'):
            print(f"   이미지: {room['imageUrl']}")
    
    # JSON 출력
    print(f"\n{'='*60}")
    print("📄 JSON 출력:")
    print(json.dumps(rooms, indent=2, ensure_ascii=False))
    
    return rooms


if __name__ == "__main__":
    asyncio.run(main())