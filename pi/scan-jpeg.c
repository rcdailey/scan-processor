/*
 * Scan every sheet in the feeder and save each page side as the JPEG the scanner produced.
 *
 * scanimage rejects SANE_FRAME_JPEG, so this minimal frontend exists to receive hardware
 * JPEG from a fujitsu backend built with -DSANE_FRAME_JPEG=0x0B. Pages are written as
 * <outdir>/page-NNNN.jpg. Options are given as name=value pairs and set by option type.
 *
 * Exit status: 0 when the feeder empties, 1 on any other error (pages written so far stay).
 */
#include <sane/sane.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#ifndef SANE_FRAME_JPEG
#define SANE_FRAME_JPEG 0x0B
#endif

static double now(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

static int set_option(SANE_Handle h, const char *pair) {
  const char *eq = strchr(pair, '=');
  if (!eq) {
    fprintf(stderr, "option '%s' is not name=value\n", pair);
    return -1;
  }
  size_t len = (size_t)(eq - pair);
  const char *value = eq + 1;

  for (SANE_Int i = 1;; i++) {
    const SANE_Option_Descriptor *d = sane_get_option_descriptor(h, i);
    if (!d) break;
    if (!d->name || strlen(d->name) != len || strncmp(d->name, pair, len) != 0) continue;

    SANE_Status st;
    SANE_Int info = 0;
    if (d->type == SANE_TYPE_STRING) {
      char *buf = calloc(1, (size_t)d->size > strlen(value) ? (size_t)d->size : strlen(value) + 1);
      strcpy(buf, value);
      st = sane_control_option(h, i, SANE_ACTION_SET_VALUE, buf, &info);
      free(buf);
    } else if (d->type == SANE_TYPE_FIXED) {
      SANE_Word w = SANE_FIX(atof(value));
      st = sane_control_option(h, i, SANE_ACTION_SET_VALUE, &w, &info);
    } else if (d->type == SANE_TYPE_INT || d->type == SANE_TYPE_BOOL) {
      SANE_Word w = strcmp(value, "yes") == 0 ? 1 : strcmp(value, "no") == 0 ? 0 : atoi(value);
      st = sane_control_option(h, i, SANE_ACTION_SET_VALUE, &w, &info);
    } else {
      fprintf(stderr, "option '%s' has an unsupported type\n", d->name);
      return -1;
    }
    if (st != SANE_STATUS_GOOD) {
      fprintf(stderr, "cannot set %s=%s: %s\n", d->name, value, sane_strstatus(st));
      return -1;
    }
    return 0;
  }
  fprintf(stderr, "no option named '%.*s'\n", (int)len, pair);
  return -1;
}

int main(int argc, char **argv) {
  if (argc < 3) {
    fprintf(stderr, "usage: %s DEVICE OUTDIR [name=value ...]\n", argv[0]);
    return 2;
  }
  const char *device = argv[1];
  const char *outdir = argv[2];

  SANE_Int version;
  if (sane_init(&version, NULL) != SANE_STATUS_GOOD) return 1;

  SANE_Handle h;
  SANE_Status st = sane_open(device, &h);
  if (st != SANE_STATUS_GOOD) {
    fprintf(stderr, "cannot open %s: %s\n", device, sane_strstatus(st));
    sane_exit();
    return 1;
  }

  int rc = 0;
  for (int i = 3; i < argc; i++) {
    if (set_option(h, argv[i]) != 0) {
      rc = 1;
      goto done;
    }
  }

  size_t bufsize = 1 << 20;
  SANE_Byte *buf = malloc(bufsize);
  double start = now();
  for (int page = 1;; page++) {
    double t0 = now();
    st = sane_start(h);
    if (st == SANE_STATUS_NO_DOCS) break;
    if (st != SANE_STATUS_GOOD) {
      fprintf(stderr, "page %d: start failed: %s\n", page, sane_strstatus(st));
      rc = 1;
      break;
    }
    double t1 = now();

    SANE_Parameters p;
    sane_get_parameters(h, &p);
    if (p.format != SANE_FRAME_JPEG) {
      fprintf(stderr, "page %d: frame format %d is not JPEG\n", page, p.format);
      rc = 1;
      break;
    }

    char path[4096];
    snprintf(path, sizeof path, "%s/page-%04d.jpg", outdir, page);
    FILE *f = fopen(path, "wb");
    if (!f) {
      perror(path);
      rc = 1;
      break;
    }
    long bytes = 0;
    SANE_Int got;
    while ((st = sane_read(h, buf, (SANE_Int)bufsize, &got)) == SANE_STATUS_GOOD) {
      fwrite(buf, 1, (size_t)got, f);
      bytes += got;
    }
    fclose(f);
    if (st != SANE_STATUS_EOF) {
      fprintf(stderr, "page %d: read failed: %s\n", page, sane_strstatus(st));
      rc = 1;
      break;
    }
    double t2 = now();
    fprintf(stderr, "page %d: start %.2fs, read %.2fs, %ld bytes, at %.2fs\n", page, t1 - t0,
            t2 - t1, bytes, t2 - start);
  }
  free(buf);

done:
  sane_cancel(h);
  sane_close(h);
  sane_exit();
  return rc;
}
