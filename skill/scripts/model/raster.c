/* The z-buffer of look.py. Triangles are in camera space (x right, y down, z forward), already cut off before the camera.
   Per pixel: near = 1/z of the nearest, tri = its number (-1: none), glass = how many panes are before it,
   tie = another color lies within eps of it, facing the same way: the two would flicker. */
#include <math.h>

void raster(int n, const double *tris, const unsigned char *front, const unsigned char *is_glass, const int *color, const double *normal,
            double f, int W, int H, double eps, float *near, int *tri, unsigned char *glass, unsigned char *tie) {
  for (int pass = 0; pass < 3; pass++) { /* 0 what is nearest, 1 what ties with it, 2 glass */
    for (int k = 0; k < n; k++) {
      if ((pass == 2) != (is_glass[k] != 0)) continue;
      double x[3], y[3], iz[3];
      for (int i = 0; i < 3; i++) {
        const double *p = tris + 9 * k + 3 * i;
        x[i] = f * p[0] / p[2] + W / 2.; y[i] = f * p[1] / p[2] + H / 2.; iz[i] = 1 / p[2];
      }
      double left = fmin(x[0], fmin(x[1], x[2])), right = fmax(x[0], fmax(x[1], x[2])), top = fmin(y[0], fmin(y[1], y[2])), bottom = fmax(y[0], fmax(y[1], y[2]));
      if (!(right >= 0 && left < W && bottom >= 0 && top < H)) continue;
      double d = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2]);
      if (fabs(d) < 1e-9) continue;
      for (int Y = fmax(top, 0); Y <= fmin(bottom, H - 1); Y++) for (int X = fmax(left, 0); X <= fmin(right, W - 1); X++) {
        double px = X + .5 - x[2], py = Y + .5 - y[2];
        double a = ((y[1] - y[2]) * px + (x[2] - x[1]) * py) / d, b = ((y[2] - y[0]) * px + (x[0] - x[2]) * py) / d, c = 1 - a - b;
        if (a < -1e-7 || b < -1e-7 || c < -1e-7) continue;
        float z = a * iz[0] + b * iz[1] + c * iz[2];
        int q = Y * W + X, w = tri[q];
        if (pass == 0) {
          if (z > near[q]) { near[q] = z; tri[q] = k; }
        } else if (pass == 1) {
          const double *u = normal + 3 * k, *v = normal + 3 * w;
          if (w >= 0 && k != w && front[k] == front[w] && color[k] != color[w] && fabs(1 / z - 1 / near[q]) < eps && u[0] * v[0] + u[1] * v[1] + u[2] * v[2] > .999) tie[q] = 1;
        } else if (z > near[q] && glass[q] < 3) glass[q]++;
      }
    }
  }
}
