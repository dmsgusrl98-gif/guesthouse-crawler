"""
제주 게스트하우스 크롤링 + 객실 정보 + Firebase 업로드 통합 스크립트
- 네이버 GraphQL API 크롤링 (목록 + 객실 상세)
- firebase_admin SDK 업로드
"""

import asyncio
import aiohttp
import json
import time
import firebase_admin
from firebase_admin import credentials, firestore


# ============================================================
# Part 1: 네이버 GraphQL 크롤러
# ============================================================

class NaverPlaceCrawler:
    def __init__(self):
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Referer': 'https://pcmap.place.naver.com/',
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
            'Content-Type': 'application/json',
            'Origin': 'https://pcmap.place.naver.com'
        }
        
        self.api_url = "https://pcmap-api.place.naver.com/place/graphql"
        
        self.jeju_coords = {
            "제주": ("126.5312", "33.4996"),
            "서귀포": ("126.5600", "33.2541"),
            "한림": ("126.2697", "33.4146"),
            "협재": ("126.2394", "33.3939"),
            "애월": ("126.3068", "33.4631"),
            "사계": ("126.2994", "33.2370"),
            "함덕": ("126.6697", "33.5433"),
            "성산": ("126.9108", "33.4370"),
            "구좌": ("126.8544", "33.5244"),
        }
        
        # 필터 키워드
        self.keywords_filter = [
            '게스트하우스', '펜션', '스테이',
            'guesthouse', 'stay', '호스텔', '게하'
        ]
        
        # 객실 정보 GraphQL 쿼리
        self.booking_details_query = """query bookingDetails($id: String!, $isNx: Boolean, $checkin: String, $checkout: String, $entry: String, $guest: String, $roomIds: String, $size: Int, $page: Int = 0) {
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
      rooms {
        reprUrl
        resocId
        resocName
        resocDesc
        cond2Val
        cond3Val
        minPrice
        maxPrice
        drtOptionList {
          iconName
          optionName
          __typename
        }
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
        subImage
        __typename
      }
      __typename
    }
    __typename
  }
}"""
    
    def get_coord_for_keyword(self, keyword):
        for region, coord in self.jeju_coords.items():
            if region in keyword:
                return coord
        return self.jeju_coords["제주"]
    
    def build_graphql_query(self, keyword, page=1, display=50):
        x, y = self.get_coord_for_keyword(keyword)
        start = (page - 1) * display + 1
        
        return [
            {
                "operationName": "getPlacesList",
                "variables": {
                    "input": {
                        "query": keyword,
                        "x": x,
                        "y": y,
                        "display": display,
                        "start": start,
                        "deviceType": "pc"
                    }
                },
                "query": """
                query getPlacesList($input: PlacesInput) {
                    places(input: $input) {
                        total
                        items {
                            id
                            name
                            roadAddress
                            address
                            category
                            phone
                            x
                            y
                        }
                    }
                }
                """
            }
        ]
    
    async def fetch_room_details(self, session, place_id: str) -> list:
        """개별 숙소의 객실 정보 가져오기"""
        rooms = []
        
        payload = [{
            "operationName": "bookingDetails",
            "variables": {
                "id": place_id,
                "page": 0,
                "isNx": False,
                "size": 50
            },
            "query": self.booking_details_query
        }]
        
        try:
            async with session.post(self.api_url, json=payload, headers=self.headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    
                    if data and isinstance(data, list) and len(data) > 0:
                        booking_details = None
                        
                        # 배열 응답에서 bookingDetails 찾기
                        for item in data:
                            bd = item.get('data', {}).get('business', {}).get('accommodationBookingDetails', {})
                            if bd:
                                booking_details = bd
                                break
                        
                        if booking_details and booking_details.get('rooms'):
                            for room in booking_details['rooms']:
                                # 가격 문자열에서 숫자 추출 ("30,000" -> 30000)
                                min_price_str = room.get('minPrice', '0') or '0'
                                min_price = int(min_price_str.replace(',', '')) if min_price_str else 0
                                
                                # 5000원 이하는 이벤트/보너스이므로 제외
                                if min_price > 5000:
                                    rooms.append({
                                        'name': room.get('resocName', ''),
                                        'price': min_price,
                                    })
        except Exception as e:
            pass  # 객실 정보 없는 숙소도 있으므로 조용히 패스
        
        return rooms
    
    async def fetch_page(self, session, keyword, page):
        query = self.build_graphql_query(keyword, page)
        
        try:
            async with session.post(self.api_url, json=query, headers=self.headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    
                    # 디버깅: 응답 구조 확인
                    if page == 1:
                        print(f"  📦 [{keyword}] 응답 타입: {type(data)}, 길이: {len(data) if isinstance(data, list) else 'N/A'}")
                    
                    if data and isinstance(data, list) and len(data) > 0:
                        first_item = data[0]
                        
                        if 'data' in first_item and first_item['data']:
                            places_data = first_item['data'].get('places', {})
                            
                            if places_data:
                                return {
                                    'total': places_data.get('total', 0),
                                    'items': places_data.get('items', [])
                                }
                            else:
                                print(f"  ⚠️ [{keyword}] places 데이터 없음")
                        else:
                            print(f"  ⚠️ [{keyword}] data 필드 없음: {list(first_item.keys())}")
                    
                    return None
                else:
                    print(f"  ❌ [{keyword}] HTTP {resp.status}")
                    return None
                    
        except Exception as e:
            print(f"  ❌ [{keyword}] 페이지 {page} 오류: {e}")
            return None
    
    def is_guesthouse(self, item):
        """게스트하우스 관련 필터링"""
        name = (item.get('name', '') or '').lower()
        category = (item.get('category', '') or '').lower()
        combined = name + ' ' + category
        return any(k in combined for k in self.keywords_filter)
    
    async def crawl_keyword(self, session, keyword, max_pages=5, use_filter=True, fetch_rooms=True):
        """단일 키워드 크롤링"""
        results = []
        seen_ids = set()
        
        print(f"🚀 [{keyword}] 시작")
        
        for page in range(1, max_pages + 1):
            page_data = await self.fetch_page(session, keyword, page)
            
            if not page_data:
                print(f"  ⚠️ [{keyword}] 페이지 {page} 데이터 없음")
                break
            
            if not page_data.get('items'):
                print(f"  ⚠️ [{keyword}] 페이지 {page} items 비어있음")
                break
            
            total = page_data['total']
            items = page_data['items']
            
            print(f"  📄 [{keyword}] 페이지 {page}: 받은 아이템 {len(items)}개, 전체 {total}개")
            
            # 필터링 (옵션)
            if use_filter:
                filtered = [item for item in items if self.is_guesthouse(item)]
                print(f"  🔍 [{keyword}] 필터 후: {len(filtered)}개")
            else:
                filtered = items
            
            # 중복 제거 및 결과 추가
            for item in filtered:
                pid = item.get('id')
                if pid and pid not in seen_ids:
                    seen_ids.add(pid)
                    
                    # 네이버 좌표: x=경도(longitude), y=위도(latitude)
                    x = item.get('x', '')
                    y = item.get('y', '')
                    
                    result = {
                        'placeId': pid,
                        'name': item.get('name', ''),
                        'category': item.get('category', '게스트하우스'),
                        'address': item.get('roadAddress', '') or item.get('address', ''),
                        'phone': item.get('phone', '') or '',
                        'instagram': '',
                        'description': '',
                        'rating': '평점 없음',
                        'rooms': [],  # 객실 정보 추가될 예정
                        'longitude': float(x) if x else None,  # 경도
                        'latitude': float(y) if y else None,   # 위도
                    }
                    
                    results.append(result)
            
            print(f"  ✅ [{keyword}] 페이지 {page} 완료: 누적 {len(results)}개")
            
            # 더 이상 데이터가 없으면 종료
            if len(items) < 50:
                break
            
            await asyncio.sleep(0.2)
        
        # 객실 정보 가져오기 (옵션)
        if fetch_rooms and results:
            print(f"  🛏️ [{keyword}] 객실 정보 수집 중... ({len(results)}개)")
            
            for i, result in enumerate(results):
                rooms = await self.fetch_room_details(session, result['placeId'])
                result['rooms'] = rooms
                
                if rooms:
                    print(f"    [{i+1}/{len(results)}] {result['name']}: {len(rooms)}개 객실")
                
                # 너무 빠른 요청 방지
                if (i + 1) % 5 == 0:
                    await asyncio.sleep(0.3)
        
        print(f"✅ [{keyword}] 최종: {len(results)}개")
        return results
    
    async def crawl_all(self, keywords, max_pages=5, use_filter=True, fetch_rooms=True):
        """모든 키워드 순차 크롤링 (객실 정보 포함 시)"""
        connector = aiohttp.TCPConnector(limit=30, limit_per_host=10)
        timeout = aiohttp.ClientTimeout(total=300)
        
        all_results = []
        
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            for kw in keywords:
                try:
                    results = await self.crawl_keyword(session, kw, max_pages, use_filter, fetch_rooms)
                    all_results.extend(results)
                except Exception as e:
                    print(f"  ❌ [{kw}] 오류: {e}")
                
                await asyncio.sleep(0.5)
        
        return all_results


# ============================================================
# Part 2: Firebase 업로드 (firebase_admin SDK)
# ============================================================

def extract_region(address):
    """주소에서 지역 추출"""
    regions = ['제주시', '한림', '애월', '사계', '함덕', '협재', '성산', '서귀포', '구좌', '조천', '표선', '남원', '대정', '안덕', '한경', '우도', '중문']
    for region in regions:
        if region in address:
            return region
    
    if '서귀포' in address:
        return '서귀포'
    return '제주시'


def get_min_price(rooms):
    """객실 중 최저가 반환 (5000원 이하 제외)"""
    if not rooms:
        return 0
    prices = [r.get('price', 0) for r in rooms if r.get('price', 0) > 5000]
    return min(prices) if prices else 0


def upload_to_firebase(guesthouses, json_file='guesthouses_detailed.json'):
    """firebase_admin SDK를 사용한 배치 업로드"""
    print("\n" + "=" * 60)
    print("🔥 Firebase 업로드 시작 (firebase_admin SDK)")
    print("=" * 60)
    
    if not guesthouses:
        print("❌ 업로드할 데이터가 없습니다.")
        return 0, 0
    
    # Firebase 초기화
    try:
        if firebase_admin._apps:
            firebase_admin.delete_app(firebase_admin.get_app())
        
        cred = credentials.Certificate('firebase-key.json')
        firebase_admin.initialize_app(cred)
        print("✅ Firebase 인증 완료")
    except Exception as e:
        print(f"❌ Firebase 인증 실패: {e}")
        return 0, len(guesthouses)
    
    # Firestore 클라이언트
    db = firestore.client()
    print("✅ Firestore 연결 완료")
    print(f"📦 업로드할 데이터: {len(guesthouses)}개\n")
    
    # 배치로 업로드 (한 번에 10개씩)
    uploaded = 0
    failed = 0
    batch_size = 10
    total_batches = (len(guesthouses) + batch_size - 1) // batch_size
    
    for i in range(0, len(guesthouses), batch_size):
        batch = db.batch()
        chunk = guesthouses[i:i + batch_size]
        current_batch = i // batch_size + 1
        
        for idx, gh in enumerate(chunk):
            doc_id = f"gh_{i + idx + 1:03d}"
            doc_ref = db.collection('guesthouses').document(doc_id)
            
            # 객실 정보에서 최저가 추출
            rooms = gh.get('rooms', [])
            min_price = get_min_price(rooms)
            
            data = {
                'id': doc_id,
                'placeId': gh.get('placeId', ''),
                'name': gh.get('name', ''),
                'category': gh.get('category', '게스트하우스'),
                'address': gh.get('address', '제주특별자치도'),
                'phone': gh.get('phone', ''),
                'instagram': gh.get('instagram', ''),
                'description': gh.get('description', ''),
                'rating': gh.get('rating', '평점 없음'),
                'region': extract_region(gh.get('address', '')),
                'type': '노파티형',
                'size': '중규모',
                'price': min_price if min_price > 0 else 50000,
                'themes': ['조용함'],
                'rooms': rooms,  # 객실 정보 포함!
                'roomCount': len(rooms),
                'latitude': gh.get('latitude'),    # 위도
                'longitude': gh.get('longitude'),  # 경도
                'createdAt': firestore.SERVER_TIMESTAMP,
            }
            
            batch.set(doc_ref, data)
        
        # 배치 커밋 (재시도 로직 포함)
        retry_count = 0
        max_retries = 3
        success = False
        
        while retry_count < max_retries and not success:
            try:
                batch.commit()
                uploaded += len(chunk)
                success = True
                print(f"[배치 {current_batch}/{total_batches}] ✅ 성공 (총 {uploaded}/{len(guesthouses)}개)")
                time.sleep(0.5)
            except Exception as e:
                retry_count += 1
                if retry_count < max_retries:
                    wait_time = retry_count * 2
                    print(f"[배치 {current_batch}/{total_batches}] ⚠️ 재시도 {retry_count}/{max_retries} ({wait_time}초 대기...)")
                    time.sleep(wait_time)
                else:
                    failed += len(chunk)
                    print(f"[배치 {current_batch}/{total_batches}] ❌ 실패: {str(e)[:80]}")
    
    return uploaded, failed


# ============================================================
# Part 3: 메인 실행
# ============================================================

async def main():
    print("=" * 60)
    print("제주 게스트하우스 크롤링 + 객실 정보 + Firebase 업로드")
    print("=" * 60)
    
    total_start = time.time()
    
    # Step 1: 크롤링
    keywords = [
        "제주 게스트하우스",
        "서귀포 게스트하우스",
        "한림 게스트하우스",
        "협재 게스트하우스",
        "애월 게스트하우스",
        "사계 게스트하우스",
        "함덕 게스트하우스",
        "성산 게스트하우스",
        "구좌 게스트하우스"
    ]
    
    print(f"\n📡 Step 1: 크롤링 ({len(keywords)}개 키워드)")
    print("-" * 60)
    
    crawl_start = time.time()
    crawler = NaverPlaceCrawler()
    
    # fetch_rooms=True: 각 숙소의 객실 정보도 가져옴
    # fetch_rooms=False: 목록만 가져옴 (빠름)
    all_results = await crawler.crawl_all(
        keywords, 
        max_pages=5, 
        use_filter=True,
        fetch_rooms=True  # 객실 정보 포함!
    )
    
    # 중복 제거
    unique = []
    seen = set()
    for r in all_results:
        name = r['name']
        if name and name not in seen:
            unique.append(r)
            seen.add(name)
    
    crawl_time = time.time() - crawl_start
    
    # 객실 정보 통계
    total_rooms = sum(len(gh.get('rooms', [])) for gh in unique)
    with_rooms = sum(1 for gh in unique if gh.get('rooms'))
    with_coords = sum(1 for gh in unique if gh.get('latitude') and gh.get('longitude'))
    
    print(f"\n✅ 크롤링 완료: {len(unique)}개 (중복 제거 전: {len(all_results)}개)")
    print(f"🛏️ 객실 정보: {with_rooms}개 숙소에서 총 {total_rooms}개 객실")
    print(f"📍 좌표 정보: {with_coords}개 숙소")
    print(f"⏱️ 크롤링 소요 시간: {crawl_time:.1f}초")
    
    # JSON 저장
    output_file = 'guesthouses_detailed.json'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(unique, f, ensure_ascii=False, indent=2)
    print(f"💾 저장됨: {output_file}")
    
    # Step 2: Firebase 업로드
    if unique:
        print(f"\n📤 Step 2: Firebase 업로드 ({len(unique)}개)")
        print("-" * 60)
        
        upload_start = time.time()
        uploaded, failed = upload_to_firebase(unique)
        upload_time = time.time() - upload_start
    else:
        print("\n⚠️ 크롤링 데이터가 없어 업로드를 건너뜁니다.")
        uploaded, failed = 0, 0
        upload_time = 0
    
    # 최종 결과
    total_time = time.time() - total_start
    
    print("\n" + "=" * 60)
    print("🎉 전체 작업 완료!")
    print("=" * 60)
    print(f"📊 크롤링: {len(unique)}개 숙소, {total_rooms}개 객실, {with_coords}개 좌표 ({crawl_time:.1f}초)")
    print(f"📤 업로드: 성공 {uploaded}개 / 실패 {failed}개 ({upload_time:.1f}초)")
    print(f"⏱️ 총 소요 시간: {total_time:.1f}초 ({total_time/60:.1f}분)")
    print("=" * 60)
    
    if uploaded > 0:
        print("\n✅ Firebase Console에서 확인:")
        print("https://console.firebase.google.com/u/0/project/guesthouse-korea/firestore/databases/-default-/data")


if __name__ == "__main__":
    asyncio.run(main())