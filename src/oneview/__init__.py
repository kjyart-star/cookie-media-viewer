"""쿠키미디어 뷰어 (패키지 이름 oneview 는 내부용). 버전은 pyproject.toml 과 같아야 한다(테스트가 확인)."""
import os

__version__ = "0.2.16"
APP_ID = "CookieMediaViewer"   # ASCII 이름: 실행 파일·캐시 폴더·설정 조직/앱 이름


def app_version() -> str:
    """화면·업데이트 비교에 쓰는 버전. CMV_FAKE_VERSION 은 업데이트 시험용 덮어쓰기."""
    return os.environ.get("CMV_FAKE_VERSION") or __version__
