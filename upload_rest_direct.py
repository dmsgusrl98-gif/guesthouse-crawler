"""
제주 게스트하우스 크롤링 + Firebase 업로드 통합 스크립트
1. 네이버 GraphQL API로 초고속 크롤링
2. Firebase Firestore에 자동 업로드
"""

import asyncio
import aiohttp
import json
import time
import requests
from google.oauth2 import service_account
from google.auth.transport.requests import Request


# ============================================================
# Part 1: 네이버 GraphQL 크롤러
# ============================================================

class NaverPlaceCrawler:
    def __init__(self):
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Referer': 'https://map.naver.com/',
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
            'Content-Type': 'application/json',
            'Origin': 'https://map.naver.com'
        }
        
        self.api_url = "https://pcmap-api.place.naver.com/graphql"
        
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
        
        self.keywords_filter = [
            '게스트하우스', '펜션', '스테이',
            'guesthouse', 'stay', '호스텔', '게하'
        ]
    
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
    
    async def fetch_page(self, session, keyword, page):
        query = self.build_graphql_query(keyword, page)
        
        try:
            async with session.post(self.api_url, json=query, headers=self.headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data and len(data) > 0:
                        places_data = data[0].get('data', {}).get('places', {})
                        return {
                            'total': places_data.get('total', 0),
                            'items': places_data.get('items', [])
                        }
                return None
        except Exception as e:
            print(f"❌ [{keyword}] 페이지 {page} 오류: {e}")
            return None
    
    async def get_place_detail(self, session, place_id):
        query = [
            {
                "operationName": "getPlaceDetail",
                "variables": {
                    "id": place_id
                },
                "query": """
                query getPlaceDetail($id: String!) {
                    place(id: $id) {
                        id
                        name
                        phone
                        roadAddress
                        description
                        homepages {
                            url
                            type
                        }
                        visitorReviews {
                            averageScore
                        }
                    }
                }
                """
            }
        ]
        
        try:
            async with session.post(self.api_url, json=query, headers=self.headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data and len(data) > 0:
                        return data[0].get('data', {}).get('place', {})
                return None
        except:
            return None
    
    def is_guesthouse(self, item):
        name = (item.get('name', '') or '').lower()
        category = (item.get('category', '') or '').lower()
        combined = name + ' ' + category
        return any(k in combined for k in self.keywords_filter)
    
    def extract_instagram(self, detail):
        if not detail:
            return ''
        
        homepages = detail.get('homepages', []) or []
        for hp in homepages:
            url = hp.get('url', '') or ''
            if 'instagram.com' in url.lower():
                return url
        return ''
    
    async def crawl_keyword(self, session, keyword, max_pages=5):
        results = []
        seen_ids = set()
        
        print(f"🚀 [{keyword}] 시작")
        
        for page in range(1, max_pages + 1):
            page_data = await self.fetch_page(session, keyword, page)
            
            if not page_data or not page_data['items']:
                break
            
            total = page_data['total']
            items = page_data['items']
            
            filtered = [item for item in items if self.is_guesthouse(item)]
            
            new_items = []
            for item in filtered:
                pid = item.get('id')
                if pid and pid not in seen_ids:
                    seen_ids.add(pid)
                    new_items.append(item)
            
            detail_tasks = [self.get_place_detail(session, item['id']) for item in new_items]
            details = await asyncio.gather(*detail_tasks, return_exceptions=True)
            
            for item, detail in zip(new_items, details):
                detail_data = detail if not isinstance(detail, Exception) else None
                
                instagram = self.extract_instagram(detail_data)
                rating = '평점 없음'
                description = ''
                phone = item.get('phone', '') or ''
                
                if detail_data:
                    reviews = detail_data.get('visitorReviews', {}) or {}
                    avg_score = reviews.get('averageScore')
                    if avg_score:
                        rating = str(avg_score)
                    description = detail_data.get('description', '') or ''
                    if not phone:
                        phone = detail_data.get('phone', '') or ''
                
                results.append({
                    'name': item.get('name', ''),
                    'category': item.get('category', '게스트하우스'),
                    'address': item.get('roadAddress', '') or item.get('address', ''),
                    'phone': phone,
                    'instagram': instagram,
                    'description': description,
                    'rating': rating,
                })
            
            print(f"📄 [{keyword}] 페이지 {page}/{max_pages}: +{len(new_items)}개 (총 {len(results)}개)")
            
            if len(items) < 50:
                break
            
            await asyncio.sleep(0.1)
        
        print(f"✅ [{keyword}] 완료: {len(results)}개")
        return results
    
    async def crawl_all(self, keywords, max_pages=5):
        connector = aiohttp.TCPConnector(limit=50, limit_per_host=20)
        timeout = aiohttp.ClientTimeout(total=60)
        
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            tasks = [self.crawl_keyword(session, kw, max_pages) for kw in keywords]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            all_results = []
            for r in results:
                if isinstance(r, list):
                    all_results.extend(r)
            
            return all_results


# ============================================================
# Part 2: Firebase 업로드
# ============================================================

def get_access_token():
    """서비스 계정으로 액세스 토큰 발급"""
    credentials = service_account.Credentials.from_service_account_file(
        'firebase-key.json',
        scopes=['https://www.googleapis.com/auth/datastore']
    )
    credentials.refresh(Request())
    return credentials.token


def upload_document(project_id, collection, doc_id, data, token):
    """Firestore REST API로 문서 업로드"""
    url = f"https://firestore.googleapis.com/v1/projects/{project_id}/databases/(default)/documents/{collection}/{doc_id}"
    
    fields = {}
    for key, value in data.items():
        if isinstance(value, str):
            fields[key] = {"stringValue": value}
        elif isinstance(value, int):
            fields[key] = {"integerValue": str(value)}
        elif isinstance(value, float):
            fields[key] = {"doubleValue": value}
        elif isinstance(value, list):
            fields[key] = {"arrayValue": {"values": [{"stringValue": str(v)} for v in value]}}
    
    payload = {"fields": fields}
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    
    field_paths = list(data.keys())
    params = {"updateMask.fieldPaths": field_paths}
    
    try:
        response = requests.patch(
            url, 
            json=payload, 
            headers=headers, 
            params=params,
            timeout=30
        )
        
        if response.status_code == 200:
            return True, "Success"
        else:
            return False, f"Status {response.status_code}: {response.text[:150]}"
        
    except requests.exceptions.Timeout:
        return False, "Timeout"
    except requests.exceptions.ConnectionError:
        return False, "Connection Error"
    except Exception as e:
        return False, str(e)[:100]


def extract_region(address):
    """주소에서 지역 추출"""
    regions = ['제주시', '한림', '애월', '사계', '함덕', '협재', '성산', '서귀포', '구좌', '조천', '표선', '남원', '대정', '안덕', '한경', '우도', '중문']
    for region in regions:
        if region in address:
            return region
    
    if '서귀포' in address:
        return '서귀포'
    return '제주시'


def upload_to_firebase(guesthouses, project_id="guesthouse-korea"):
    """Firebase에 업로드"""
    print("\n" + "=" * 60)
    print("🔥 Firebase 업로드 시작")
    print("=" * 60)
    
    try:
        token = get_access_token()
        print("✅ 인증 토큰 발급 완료\n")
    except Exception as e:
        print(f"❌ 인증 실패: {e}")
        return 0, len(guesthouses)
    
    uploaded = 0
    failed = 0
    
    for idx, gh in enumerate(guesthouses, 1):
        doc_id = f"gh_{idx:03d}"
        
        data = {
            'id': doc_id,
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
            'price': 100000,
            'themes': ['조용함'],
        }
        
        success_flag, message = upload_document(project_id, 'guesthouses', doc_id, data, token)
        
        if success_flag:
            uploaded += 1
            print(f"[{idx}/{len(guesthouses)}] ✅ {gh['name']}")
        else:
            failed += 1
            print(f"[{idx}/{len(guesthouses)}] ❌ {gh['name']} - {message}")
        
        time.sleep(0.2)
    
    return uploaded, failed


# ============================================================
# Part 3: 메인 실행
# ============================================================

async def main():
    print("=" * 60)
    print("제주 게스트하우스 크롤링 + Firebase 업로드")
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
    all_results = await crawler.crawl_all(keywords, max_pages=5)
    
    # 중복 제거
    unique = []
    seen = set()
    for r in all_results:
        name = r['name']
        if name and name not in seen:
            unique.append(r)
            seen.add(name)
    
    crawl_time = time.time() - crawl_start
    
    print(f"\n✅ 크롤링 완료: {len(unique)}개 (중복 제거 전: {len(all_results)}개)")
    print(f"⏱️ 크롤링 소요 시간: {crawl_time:.1f}초")
    
    # JSON 저장
    with open('guesthouses_detailed.json', 'w', encoding='utf-8') as f:
        json.dump(unique, f, ensure_ascii=False, indent=2)
    print(f"💾 저장됨: guesthouses_detailed.json")
    
    # Step 2: Firebase 업로드
    print(f"\n📤 Step 2: Firebase 업로드 ({len(unique)}개)")
    print("-" * 60)
    
    upload_start = time.time()
    uploaded, failed = upload_to_firebase(unique)
    upload_time = time.time() - upload_start
    
    # 최종 결과
    total_time = time.time() - total_start
    
    print("\n" + "=" * 60)
    print("🎉 전체 작업 완료!")
    print("=" * 60)
    print(f"📊 크롤링: {len(unique)}개 수집 ({crawl_time:.1f}초)")
    print(f"📤 업로드: 성공 {uploaded}개 / 실패 {failed}개 ({upload_time:.1f}초)")
    print(f"⏱️ 총 소요 시간: {total_time:.1f}초 ({total_time/60:.1f}분)")
    print("=" * 60)
    
    if uploaded > 0:
        print("\n✅ Firebase Console에서 확인:")
        print("https://console.firebase.google.com/u/0/project/guesthouse-korea/firestore")


if __name__ == "__main__":
    asyncio.run(main())