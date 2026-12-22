from oneview import qa


def test_frame_image_formula():
    im = qa.frame_image(64, 32, 3, "T", 10)
    assert im.size == (64, 32)
    # 표식(왼쪽 위 흰 사각형) 밖의 한 점: R=x*255//w+hue, G=y*255//h, B=n*8+hue
    assert im.getpixel((40, 28)) == ((40 * 255 // 64 + 10) % 256, 28 * 255 // 32, (3 * 8 + 10) % 256)
    assert im.getpixel((1, 1)) == (255, 255, 255)


def test_min_media_sequences(tmp_path, monkeypatch):
    # 큰 영상 대용 세트를 통째로 만들면 느리니 크기만 줄여 구조만 확인
    monkeypatch.setattr(qa, "frame_image", lambda w, h, n, label, hue: qa.Image.new("RGB", (8, 8)))
    root = qa.make_minimal_media(tmp_path / "m")
    assert len(list((root / "seq").glob("*.png"))) == 30
    assert len(list((root / "a_seq").glob("*.png"))) == 72 and (root / "a_seq" / "a_0001.png").exists()
    assert qa.detect_sequence(root / "a_seq" / "a_0001.png").count == 72
    assert (root / "big_6000x4000.jpg").exists()
