"""3D 화면의 문구 표(키 -> (한국어, English)). i18n.STR 와 같은 모양이라, 본 앱에 이을 때 이 표를 그대로 i18n.STR 에 합치고
i18n_ja·i18n_zh 에 같은 키를 더한 뒤 t 를 i18n.tr 로 바꾸면 된다. 그때까지 일본어·중국어 화면은 영어로 나온다."""
from __future__ import annotations

from . import i18n

STR = {
    "m3d.mode": ("보기 방식", "Shading"),
    "m3d.mode.material": ("재질", "Material"),
    "m3d.mode.material.d": ("색·텍스처", "Color and textures"),
    "m3d.mode.clay": ("클레이", "Clay"),
    "m3d.mode.clay.d": ("형태·윤곽", "Form and outline"),
    "m3d.mode.wire": ("와이어프레임", "Wireframe"),
    "m3d.mode.wire.d": ("면 구조", "Face structure"),

    "m3d.zoom_in": ("확대", "Zoom in"),
    "m3d.zoom_out": ("축소", "Zoom out"),
    "m3d.home": ("처음 시점으로", "Reset view"),
    "m3d.fit": ("화면에 맞추기", "Fit to view"),
    "m3d.grid": ("바닥 격자", "Floor grid"),
    "m3d.spin": ("자동 회전", "Auto rotate"),
    "m3d.help": ("도움말", "Help"),
    "m3d.hint": ("끌어서 회전 · 휠/핀치로 확대", "Drag to rotate · Scroll or pinch to zoom"),
    "m3d.help.text": (
        "왼쪽 끌기\t회전\n오른쪽 끌기 · ⇧+왼쪽 끌기\t이동\n휠 · 핀치\t커서 위치로 확대/축소\n가운데 클릭\t그 지점을 중심으로\n가운데 끌기\t이동\n오른쪽 클릭\t메뉴\n축 표시의 X/Y/Z\t그 방향에서 보기",
        "Left drag\tRotate\nRight drag · Shift + left drag\tMove\nScroll · Pinch\tZoom at the cursor\nMiddle click\tCenter on that point\nMiddle drag\tMove\nRight click\tMenu\nX/Y/Z on the axis widget\tLook from that side"),

    "m3d.view": ("시점", "View"),
    "m3d.view.iso": ("등각", "Isometric"),
    "m3d.view.front": ("앞", "Front"),
    "m3d.view.back": ("뒤", "Back"),
    "m3d.view.left": ("왼쪽", "Left"),
    "m3d.view.right": ("오른쪽", "Right"),
    "m3d.view.top": ("위", "Top"),
    "m3d.view.bottom": ("아래", "Bottom"),
    "m3d.view.free": ("자유 시점", "Free view"),

    "m3d.info.general": ("일반", "General"),
    "m3d.info.name": ("파일 이름", "File name"),
    "m3d.info.format": ("형식", "Format"),
    "m3d.info.size": ("크기", "Size"),
    "m3d.info.unit": ("파일 단위", "File unit"),
    "m3d.info.unit.none": ("정보 없음", "Not specified"),
    "m3d.info.unit.voxel": ("복셀", "Voxel"),
    "m3d.info.app": ("만든 프로그램", "Made with"),
    "m3d.info.objects": ("객체", "Objects"),
    "m3d.info.shape": ("형상", "Geometry"),
    "m3d.info.tris": ("삼각형", "Triangles"),
    "m3d.info.verts": ("점", "Points"),
    "m3d.info.w": ("가로 (X)", "Width (X)"),
    "m3d.info.d": ("세로 (Z)", "Depth (Z)"),
    "m3d.info.h": ("높이 (Y)", "Height (Y)"),
    "m3d.info.mat": ("재질", "Materials"),
    "m3d.info.mats": ("재질 수", "Materials"),
    "m3d.info.tex": ("포함된 텍스처", "Embedded textures"),
    "m3d.info.tex_ext": ("바깥 텍스처", "External textures"),
    "m3d.info.anim": ("애니메이션", "Animation"),
    "m3d.info.anims": ("동작 수", "Clips"),
    "m3d.info.len": ("길이", "Length"),
    "m3d.info.sec": ("{n}초", "{n} s"),
    "m3d.info.screen": ("화면", "Display"),
    "m3d.light": ("조명 밝기", "Light"),
    "m3d.bg": ("배경", "Background"),
    "m3d.bg.dark": ("어둡게", "Dark"),
    "m3d.bg.mid": ("중간", "Medium"),
    "m3d.bg.light": ("밝게", "Light"),

    "m3d.play": ("재생", "Play"),
    "m3d.pause": ("멈춤", "Pause"),
    "m3d.loop": ("반복", "Loop"),
    "m3d.clip": ("동작 {n}", "Clip {n}"),

    "m3d.loading": ("불러오는 중…", "Loading…"),
    "m3d.blend.busy": ("Blender 로 3D 를 준비하는 중…", "Preparing 3D with Blender…"),
    "m3d.blend.preview": ("파일 안 미리보기 그림", "Preview stored in the file"),
    "m3d.blend.none": ("이 파일에는 미리보기 그림이 없습니다", "This file has no stored preview"),

    # 회색으로 보이는 이유 등(scene.Builder.note 의 code)
    "m3d.note.no_mtl": ("재질 파일(MTL)이 없어 회색으로 보입니다", "Shown in gray: no material file (MTL)"),
    "m3d.note.tex_missing": ("텍스처 파일 {n}개를 찾지 못해 그 부분은 회색으로 보입니다", "{n} texture file(s) not found; those parts are gray"),
    "m3d.note.tex_format": ("읽을 수 없는 텍스처가 있어 그 부분은 회색으로 보입니다", "Some textures cannot be read; those parts are gray"),
    "m3d.note.no_color": ("색 정보가 없는 파일이라 회색으로 보입니다", "Shown in gray: the file has no color data"),
    "m3d.note.no_material": ("재질 정보가 없는 파일이라 회색으로 보입니다", "Shown in gray: the file has no materials"),
    "m3d.note.no_mesh": ("면이 없는 파일입니다. 위치 점 {n}개만 보여 줍니다", "No faces in this file; showing {n} position points"),
    "m3d.note.splat": ("가우시안 스플랫 파일입니다. 점으로만 보여 줍니다", "Gaussian splat file; shown as points only"),

    # 열지 못한 이유(scene.ModelError 의 code)
    "m3d.err.bad": ("파일이 손상되었거나 읽을 수 없는 내용입니다", "The file is damaged or cannot be read"),
    "m3d.err.version": ("지원하지 않는 버전의 파일입니다", "This file version is not supported"),
    "m3d.err.compressed": ("지원하지 않는 방식으로 압축된 모델입니다", "The model uses an unsupported compression"),
    "m3d.err.missing": ("파일 또는 함께 있어야 할 파일을 찾을 수 없습니다", "The file, or a file it needs, was not found"),
    "m3d.err.empty": ("보여 줄 형태가 없는 파일입니다", "There is nothing to show in this file"),
    "m3d.err.too_big": ("너무 커서 보여 줄 수 없습니다", "The model is too large to show"),
    "m3d.err.crash": ("파일을 읽다가 멈췄습니다. 손상된 파일일 수 있습니다", "Reading stopped unexpectedly; the file may be damaged"),
    "m3d.err.timeout": ("파일을 읽는 데 너무 오래 걸립니다", "Reading the file is taking too long"),
    "m3d.err.no_blender": ("3D 로 보려면 Blender 가 설치되어 있어야 합니다", "Blender must be installed to show this in 3D"),
    "m3d.err.blender_failed": ("Blender 로 변환하지 못했습니다", "Blender could not convert the file"),
    "m3d.err.gl": ("그래픽 드라이버가 OpenGL 4.1 을 지원하지 않습니다", "The graphics driver does not support OpenGL 4.1"),
}


def t(key: str, /, **kw) -> str:
    v = STR.get(key)
    s = key if v is None else v[0] if i18n.language() == "ko" else v[1]
    return s.format(**kw) if kw else s
