/* 파인더 썸네일용 디코더: 앱이 묶은 ffmpeg 라이브러리로 영상 한 프레임을 뽑는다.
 * 어떤 파일이 와도 시간(limit_sec)·읽는 양(MAX_READ)·화소 수(MAX_PIXELS) 안에서 끝난다. 파일 말고는 열지 않는다. */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/avstring.h>
#include <libavutil/display.h>
#include <libavutil/pixdesc.h>
#include <libavutil/time.h>
#include <libswscale/swscale.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include "decode.h"

#define MAX_READ   (384LL << 20)          /* 한 번 여는 동안 읽는 최대 바이트 */
#define MAX_PIXELS (8704LL * 4608LL)      /* 8K 까지 */
#define MAX_FRAMES 900                    /* 뒤 장면을 찾으며 디코딩하는 최대 프레임 수 */
#define DARK       16                     /* 평균 밝기가 이보다 낮으면 검은 화면 */
/* 이름과 내용이 다른 파일(mp4 를 .mkv 로 바꾼 것 등)까지만. 다른 파일·주소를 따라가는 목록 형식(hls·concat 등)은 뺀다 */
#define FORMATS "matroska,webm,avi,flv,live_flv,mov,mp4,mpegts,mpeg,asf,ogg"

typedef struct {
    AVFormatContext *f;
    AVCodecContext *c;
    int v;                                /* 영상 스트림 번호 */
    int64_t deadline;                     /* av_gettime_relative() 기준 */
} Video;

typedef struct {
    uint8_t *rgba;
    int w, h, luma;
} Image;

static int expired(const Video *s) {
    if (av_gettime_relative() > s->deadline) return 1;
    return s->f && s->f->pb && s->f->pb->bytes_read > MAX_READ;
}

static int interrupt(void *opaque) { return expired(opaque); }

static void close_video(Video *s) {
    avcodec_free_context(&s->c);
    avformat_close_input(&s->f);
}

static const char *open_video(Video *s, const char *url) {
    AVDictionary *opt = NULL;
    s->f = avformat_alloc_context();
    if (!s->f) return "memory";
    s->f->interrupt_callback = (AVIOInterruptCB){interrupt, s};
    av_dict_set(&opt, "protocol_whitelist", "file", 0);
    av_dict_set(&opt, "format_whitelist", FORMATS, 0);
    av_dict_set(&opt, "probesize", "8000000", 0);
    av_dict_set(&opt, "analyzeduration", "3000000", 0);
    int e = avformat_open_input(&s->f, url, NULL, &opt);
    av_dict_free(&opt);
    if (e < 0) return "open";
    if (avformat_find_stream_info(s->f, NULL) < 0) return "stream info";
    s->v = av_find_best_stream(s->f, AVMEDIA_TYPE_VIDEO, -1, -1, NULL, 0);
    if (s->v < 0 || (s->f->streams[s->v]->disposition & AV_DISPOSITION_ATTACHED_PIC)) return "no video";
    AVStream *st = s->f->streams[s->v];
    AVCodecParameters *p = st->codecpar;
    if ((int64_t)p->width * p->height > MAX_PIXELS) return "too large";
    const AVCodec *dec = NULL;
    const AVDictionaryEntry *alpha = av_dict_get(st->metadata, "alpha_mode", NULL, 0);
    if (alpha && atoi(alpha->value))      /* 투명 webm: 기본 vp8/vp9 디코더는 알파를 버린다 */
        dec = avcodec_find_decoder_by_name(p->codec_id == AV_CODEC_ID_VP9 ? "libvpx-vp9" : "libvpx");
    if (!dec) dec = avcodec_find_decoder(p->codec_id);
    if (!dec) return "no decoder";
    s->c = avcodec_alloc_context3(dec);
    if (!s->c || avcodec_parameters_to_context(s->c, p) < 0) return "codec";
    s->c->thread_count = 4;
    s->c->thread_type = FF_THREAD_SLICE;  /* 한 장만 필요하므로 프레임 병렬(출력 지연)은 쓰지 않는다 */
    s->c->max_pixels = MAX_PIXELS;
    AVDictionary *copt = NULL;
    if (!strcmp(dec->name, "libdav1d")) av_dict_set(&copt, "max_frame_delay", "1", 0);
    e = avcodec_open2(s->c, dec, &copt);
    av_dict_free(&copt);
    return e < 0 ? "codec open" : NULL;
}

/* target(스트림 시간, AV_NOPTS_VALUE 면 처음 나온 프레임) 에 닿을 때까지 디코딩해 마지막 프레임을 out 에 담는다 */
static int decode(Video *s, int64_t target, AVFrame *out) {
    AVPacket *pk = av_packet_alloc();
    AVFrame *fr = av_frame_alloc();
    int got = 0, done = 0, frames = 0, eof = 0;
    if (!pk || !fr) done = 1;
    while (!done && !expired(s) && frames < MAX_FRAMES) {
        if (!eof) {
            if (av_read_frame(s->f, pk) < 0) {
                eof = 1;
                avcodec_send_packet(s->c, NULL);
            } else {
                if (pk->stream_index == s->v) avcodec_send_packet(s->c, pk);   /* 깨진 패킷은 건너뛴다 */
                av_packet_unref(pk);
            }
        }
        int r = 0;
        while (!done && (r = avcodec_receive_frame(s->c, fr)) >= 0) {
            int64_t t = fr->best_effort_timestamp;
            done = target == AV_NOPTS_VALUE || t == AV_NOPTS_VALUE || t >= target || ++frames >= MAX_FRAMES;
            av_frame_unref(out);
            av_frame_move_ref(out, fr);
            got = 1;
        }
        if (eof && r < 0) break;
    }
    av_frame_free(&fr);
    av_packet_free(&pk);
    return got;
}

/* 화면에 보여야 할 방향(시계 방향 0·90·180·270) */
static int rotation(const Video *s, const AVFrame *fr) {
    const int32_t *m = NULL;
    const AVFrameSideData *fs = av_frame_get_side_data(fr, AV_FRAME_DATA_DISPLAYMATRIX);
    if (fs && fs->size >= 36) {
        m = (const int32_t *)fs->data;
    } else {
        const AVCodecParameters *p = s->f->streams[s->v]->codecpar;
        const AVPacketSideData *sd = av_packet_side_data_get(p->coded_side_data, p->nb_coded_side_data,
                                                             AV_PKT_DATA_DISPLAYMATRIX);
        if (sd && sd->size >= 36) m = (const int32_t *)sd->data;
    }
    if (!m) return 0;
    double a = -av_display_rotation_get(m);
    if (isnan(a)) return 0;
    return (((int)lround(a / 90.0) % 4) + 4) % 4 * 90;
}

static int render(Video *s, AVFrame *fr, int maxw, int maxh, Image *img) {
    int sw = fr->width, sh = fr->height;
    if (sw <= 0 || sh <= 0 || (int64_t)sw * sh > MAX_PIXELS) return 0;
    /* 화소 비율(SAR)은 늘리지 않고 한쪽을 줄여서 맞춘다 */
    double dw = sw, dh = sh;
    AVRational sar = av_guess_sample_aspect_ratio(s->f, s->f->streams[s->v], fr);
    if (sar.num > 0 && sar.den > 0) {
        double a = av_q2d(sar);
        if (a > 0.1 && a < 10) {
            if (a > 1) dh /= a;
            else dw *= a;
        }
    }
    int rot = rotation(s, fr), turned = rot == 90 || rot == 270;
    double k = 1, kw = maxw / (turned ? dh : dw), kh = maxh / (turned ? dw : dh);
    if (kw < k) k = kw;
    if (kh < k) k = kh;
    int w = (int)lround(dw * k), h = (int)lround(dh * k);
    if (w < 1) w = 1;
    if (h < 1) h = 1;

    struct SwsContext *sws = sws_getContext(sw, sh, fr->format, w, h, AV_PIX_FMT_RGBA,
                                            SWS_BILINEAR, NULL, NULL, NULL);
    if (!sws) return 0;
    int cs = fr->colorspace == AVCOL_SPC_BT2020_NCL ? SWS_CS_BT2020
           : fr->colorspace == AVCOL_SPC_BT709 || (fr->colorspace == AVCOL_SPC_UNSPECIFIED && sh >= 720)
             ? SWS_CS_ITU709 : SWS_CS_ITU601;
    const AVPixFmtDescriptor *d = av_pix_fmt_desc_get(fr->format);
    if (d && !(d->flags & AV_PIX_FMT_FLAG_RGB))
        sws_setColorspaceDetails(sws, sws_getCoefficients(cs), fr->color_range == AVCOL_RANGE_JPEG,
                                 sws_getCoefficients(SWS_CS_DEFAULT), 1, 0, 1 << 16, 1 << 16);
    /* sws 는 줄 끝을 조금 넘겨 쓸 수 있어 여유 있는 버퍼에 만든 뒤 옮긴다 */
    int stride = (w * 4 + 127) & ~63;
    uint8_t *tmp = av_malloc((size_t)stride * (h + 1));
    uint8_t *px = malloc((size_t)w * h * 4);
    if (!tmp || !px) {
        av_free(tmp);
        free(px);
        sws_freeContext(sws);
        return 0;
    }
    uint8_t *dst[4] = {tmp};
    int ls[4] = {stride};
    sws_scale(sws, (const uint8_t *const *)fr->data, fr->linesize, 0, sh, dst, ls);
    sws_freeContext(sws);

    int ow = turned ? h : w, oh = turned ? w : h;
    int64_t sum = 0, count = 0;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            const uint8_t *in = tmp + (size_t)y * stride + x * 4;
            int a = in[3];
            int ox = rot == 90 ? h - 1 - y : rot == 180 ? w - 1 - x : rot == 270 ? y : x;
            int oy = rot == 90 ? x : rot == 180 ? h - 1 - y : rot == 270 ? w - 1 - x : y;
            uint8_t *o = px + ((size_t)oy * ow + ox) * 4;
            for (int i = 0; i < 3; i++) o[i] = (uint8_t)((in[i] * a + 127) / 255);
            o[3] = (uint8_t)a;
            if (a > 16) {
                sum += (in[0] * 54 + in[1] * 183 + in[2] * 19) >> 8;
                count++;
            }
        }
    }
    av_free(tmp);
    img->rgba = px;
    img->w = ow;
    img->h = oh;
    img->luma = count ? (int)(sum / count) : 0;
    return 1;
}

int cmv_thumbnail(const char *path, int maxw, int maxh, double limit_sec,
                  uint8_t **rgba, int *w, int *h, char *err, int errlen) {
    int64_t start = av_gettime_relative(), limit = (int64_t)(limit_sec * 1e6);
    Video s = {0};
    Image best = {0};
    AVFrame *fr = av_frame_alloc();
    char *url = av_asprintf("file:%s", path);
    const char *why = "memory";
    av_log_set_level(AV_LOG_QUIET);
    if (!fr || !url || maxw < 1 || maxh < 1) goto end;

    /* 열기와 첫 장면까지는 제한의 절반. 탐색이 끝나지 않는 파일은 남은 시간에 처음부터 읽는다 */
    s.deadline = start + limit / 2;
    if ((why = open_video(&s, url))) goto end;
    why = "no frame";
    AVStream *st = s.f->streams[s.v];
    int64_t dur = s.f->duration > 0 ? s.f->duration : 0;
    int64_t base = s.f->start_time != AV_NOPTS_VALUE ? s.f->start_time : 0;
    static const double frac[3] = {0.10, 0.30, 0.55};
    static const int64_t fixed[3] = {0, 2 * AV_TIME_BASE, 8 * AV_TIME_BASE};   /* 길이를 모를 때 */
    for (int i = 0; i < 3; i++) {
        int64_t at = base + (dur ? (int64_t)(dur * frac[i]) : fixed[i]);
        int64_t ts = av_rescale_q(at, AV_TIME_BASE_Q, st->time_base);
        if (dur) {
            if (av_seek_frame(s.f, s.v, ts, AVSEEK_FLAG_BACKWARD) < 0 && i > 0) break;
            avcodec_flush_buffers(s.c);
        }
        /* 첫 번째는 가까운 키프레임을 바로 쓰고, 검은 화면이었으면 목표 시각까지 따라간다 */
        av_frame_unref(fr);
        if (!decode(&s, i ? ts : AV_NOPTS_VALUE, fr)) break;
        Image img = {0};
        if (!render(&s, fr, maxw, maxh, &img)) break;
        if (!best.rgba || img.luma > best.luma) {
            free(best.rgba);
            best = img;
        } else {
            free(img.rgba);
        }
        int64_t used = av_gettime_relative() - start;
        if (best.luma >= DARK || used > limit / 2) break;
        s.deadline = start + limit * 3 / 4;
    }
    if (!best.rgba) {
        /* 잘린 파일처럼 탐색 뒤에 프레임이 없으면 처음부터 */
        close_video(&s);
        s.deadline = start + limit;
        const char *again = open_video(&s, url);
        av_frame_unref(fr);
        if (!again && decode(&s, AV_NOPTS_VALUE, fr)) render(&s, fr, maxw, maxh, &best);
    }
end:
    close_video(&s);
    av_frame_free(&fr);
    av_free(url);
    if (!best.rgba) {
        snprintf(err, errlen, "%s", why);
        return -1;
    }
    *rgba = best.rgba;
    *w = best.w;
    *h = best.h;
    return 0;
}
