#include <stdint.h>

/* 영상 파일에서 썸네일 한 장을 뽑는다.
 * maxw·maxh: 결과가 들어가야 할 최대 화소 크기(원본보다 키우지 않는다). limit_sec: 전체 시간 제한.
 * 성공하면 0 을 돌려주고 *rgba 에 알파를 미리 곱한 RGBA(w*4 간격, free() 로 해제)를 담는다.
 * 실패하면 음수를 돌려주고 err 에 이유를 적는다. */
int cmv_thumbnail(const char *path, int maxw, int maxh, double limit_sec,
                  uint8_t **rgba, int *w, int *h, char *err, int errlen);
