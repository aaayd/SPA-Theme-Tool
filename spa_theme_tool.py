#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Licensed under the PolyForm Noncommercial License 1.0.0 - see LICENSE.md. Commercial use is not permitted.
import argparse
import array
import binascii
import colorsys
import concurrent.futures
import hashlib
import io
import os
import queue
import random
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import traceback
import zlib

try:
    from PIL import Image, ImageChops, ImageOps
except ImportError:
    Image = None
try:
    import zopfli.zlib as zopfli_zlib
except ImportError:
    zopfli_zlib = None

APP_NAME = 'SpaThemeTool'
DATA_DIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), APP_NAME)
ARCHIVE_NAME = 'image.iarc'
STOCK_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'Themes', 'Stock')
SKINS = [('S0', 'Default'), ('S1', 'ChromeRings'), ('S2', 'Performance'),
         ('S3', 'Minimalistic')]
SKIN_RE = re.compile(r'_(S[0-4]|PS1)(?=[_.])')


class ToolError(Exception):
    pass


HELPER_CS = r'''
using System;
using System.IO;
using System.Collections.Generic;
public static class VbfLzss {
    const int N = 1024, MAXLEN = 17, MAXDIST = 1000;

    static int Bits(byte[] d, long pos, int n) {
        int i = (int)(pos >> 3);
        int v = (d[i] << 16) | ((i + 1 < d.Length ? d[i + 1] : 0) << 8) | (i + 2 < d.Length ? d[i + 2] : 0);
        return (v >> (24 - (int)(pos & 7) - n)) & ((1 << n) - 1);
    }

    class Writer {
        public byte[] buf = new byte[1 << 20];
        public long len = 0;
        ulong acc = 0; int nb = 0;
        void Put(byte b) {
            if (len == buf.Length) { byte[] t = new byte[buf.Length * 2L > 0x7FFFFFC7 ? 0x7FFFFFC7 : buf.Length * 2]; Array.Copy(buf, t, len); buf = t; }
            buf[len++] = b;
        }
        public void Add(uint v, int n) {
            acc = (acc << n) | v; nb += n;
            while (nb >= 8) { Put((byte)(acc >> (nb - 8))); nb -= 8; }
        }
        public void Copy(byte[] src, long from, long to) {
            while (from < to && (from & 7) != 0) { Add((uint)((src[from >> 3] >> (int)(7 - (from & 7))) & 1), 1); from++; }
            while (to - from >= 8) { Add(src[from >> 3], 8); from += 8; }
            while (from < to) { Add((uint)((src[from >> 3] >> (int)(7 - (from & 7))) & 1), 1); from++; }
        }
        public void Finish() { if (nb > 0) { Put((byte)((acc << (8 - nb)) & 0xFF)); nb = 0; } }
        public void Save(string path) { using (FileStream o = File.Create(path)) o.Write(buf, 0, (int)len); }
    }

    static byte[] DecArray(byte[] d) {
        byte[] win = new byte[N];
        int r = 1;
        byte[] o = new byte[Math.Max(1 << 20, d.Length * 2)];
        long on = 0;
        long nbits = (long)d.Length * 8, pos = 0;
        while (true) {
            if (pos + 9 > nbits) break;
            if (on + 32 > o.Length) { byte[] t = new byte[(int)Math.Min(0x7FFFFFC7L, o.Length * 2L)]; Array.Copy(o, t, on); o = t; }
            if (Bits(d, pos, 1) == 1) {
                byte c = (byte)Bits(d, pos + 1, 8); pos += 9;
                o[on++] = c; win[r] = c; r = (r + 1) & (N - 1);
            } else {
                if (pos + 11 > nbits) break;
                int i = Bits(d, pos + 1, 10);
                if (i == 0) break;
                if (pos + 15 > nbits) throw new Exception("truncated stream");
                int j = Bits(d, pos + 11, 4) + 2; pos += 15;
                for (int k = 0; k < j; k++) {
                    byte c = win[(i + k) & (N - 1)];
                    o[on++] = c; win[r] = c; r = (r + 1) & (N - 1);
                }
            }
        }
        byte[] res = new byte[on];
        Array.Copy(o, res, on);
        return res;
    }

    static void Span(byte[] s, int a, int b, Writer w) {
        int[] head = new int[65536];
        for (int i = 0; i < 65536; i++) head[i] = -1;
        int[] prev = new int[N];
        for (int q = Math.Max(0, a - (N - 1)); q < a; q++) {
            if (q + 1 < s.Length) { int h = s[q] | (s[q + 1] << 8); prev[q & (N - 1)] = head[h]; head[h] = q; }
        }
        int p = a;
        while (p < b) {
            int bestLen = 0, bestPos = 0;
            if (p + 1 < b) {
                int c = head[s[p] | (s[p + 1] << 8)];
                int maxl = Math.Min(MAXLEN, b - p);
                int tries = 0;
                while (c >= 0 && p - c <= MAXDIST && tries < 128) {
                    if (((c + 1) & (N - 1)) != 0) {
                        int l = 0;
                        while (l < maxl && s[c + l] == s[p + l]) l++;
                        if (l > bestLen) { bestLen = l; bestPos = c; if (l == maxl) break; }
                    }
                    int nx = prev[c & (N - 1)];
                    if (nx >= c) break;
                    c = nx; tries++;
                }
            }
            int adv;
            if (bestLen >= 2) { w.Add((uint)((((bestPos + 1) & (N - 1)) << 4) | (bestLen - 2)), 15); adv = bestLen; }
            else { w.Add(0x100u | s[p], 9); adv = 1; }
            for (int k = 0; k < adv; k++) {
                if (p + 1 < s.Length) { int h = s[p] | (s[p + 1] << 8); prev[p & (N - 1)] = head[h]; head[h] = p; }
                p++;
            }
        }
    }

    static void Dec(string inp, string outp) {
        File.WriteAllBytes(outp, DecArray(File.ReadAllBytes(inp)));
    }

    static void Enc(string inp, string outp) {
        byte[] s = File.ReadAllBytes(inp);
        Writer w = new Writer();
        Span(s, 0, s.Length, w);
        w.Add(0, 11);
        w.Finish();
        w.Save(outp);
    }

    static List<long[]> Locate(byte[] d, List<long[]> spans) {
        List<long[]> res = new List<long[]>();
        long nbits = (long)d.Length * 8, pos = 0, on = 0, cb = 0, co = 0;
        int j = 0;
        bool inSpan = false;
        while (true) {
            while (j < spans.Count) {
                if (!inSpan) {
                    if (on <= spans[j][0]) { cb = pos; co = on; break; }
                    inSpan = true;
                }
                if (on >= spans[j][1] + N) { res.Add(new long[] { cb, co, pos, on }); j++; inSpan = false; continue; }
                break;
            }
            if (j >= spans.Count) return res;
            if (pos + 9 > nbits) break;
            if (Bits(d, pos, 1) == 1) { pos += 9; on += 1; }
            else {
                if (pos + 11 > nbits) break;
                if (Bits(d, pos + 1, 10) == 0) break;
                on += Bits(d, pos + 11, 4) + 2; pos += 15;
            }
        }
        while (j < spans.Count) { res.Add(new long[] { cb, co, pos, on }); j++; }
        return res;
    }

    static void Splice(string oldComp, string newRaw, string outp) {
        byte[] comp = File.ReadAllBytes(oldComp);
        byte[] nw = File.ReadAllBytes(newRaw);
        byte[] old = DecArray(comp);
        if (old.Length != nw.Length) throw new Exception("length mismatch: stock " + old.Length + " new " + nw.Length);
        List<long[]> spans = new List<long[]>();
        int n = nw.Length, reach = N + 64;
        for (int i = 0; i < n; i++) {
            if (old[i] == nw[i]) continue;
            if (spans.Count > 0 && i <= spans[spans.Count - 1][1] + reach) spans[spans.Count - 1][1] = i + 1;
            else spans.Add(new long[] { i, i + 1 });
        }
        old = null;
        if (spans.Count == 0) { File.WriteAllBytes(outp, comp); Console.WriteLine("nothing to re-encode"); return; }
        List<long[]> loc = Locate(comp, spans);
        if (loc.Count != spans.Count) throw new Exception("could not locate every change in the stock stream");
        Writer w = new Writer();
        long cur = 0, total = (long)comp.Length * 8, redone = 0;
        foreach (long[] q in loc) {
            if (q[0] < cur) throw new Exception("overlapping spans");
            w.Copy(comp, cur, q[0]);
            Span(nw, (int)q[1], (int)q[3], w);
            redone += q[3] - q[1];
            cur = q[2];
        }
        w.Copy(comp, cur, total);
        w.Finish();
        byte[] chk = DecArray(SubArray(w));
        if (chk.Length != nw.Length) throw new Exception("self-check failed: length");
        for (int i = 0; i < n; i++) if (chk[i] != nw[i]) throw new Exception("self-check failed at " + i);
        w.Save(outp);
        Console.WriteLine(loc.Count + " span(s), " + redone + " bytes re-encoded, rest of the stock stream kept bit for bit");
    }

    static byte[] SubArray(Writer w) {
        byte[] r = new byte[w.len];
        Array.Copy(w.buf, r, w.len);
        return r;
    }

    public static int Main(string[] a) {
        try {
            if (a.Length == 3 && a[0] == "d") { Dec(a[1], a[2]); return 0; }
            if (a.Length == 3 && a[0] == "c") { Enc(a[1], a[2]); return 0; }
            if (a.Length == 4 && a[0] == "s") { Splice(a[1], a[2], a[3]); return 0; }
            Console.Error.WriteLine("usage: d|c <in> <out> | s <stock compressed> <new raw> <out>");
            return 2;
        } catch (Exception e) { Console.Error.WriteLine(e.ToString()); return 1; }
    }
}
'''

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def ensure_helper():
    os.makedirs(DATA_DIR, exist_ok=True)
    tag = hashlib.sha256(HELPER_CS.encode()).hexdigest()[:16]
    exe = os.path.join(DATA_DIR, 'vbf_lzss_%s.exe' % tag)
    if os.path.isfile(exe):
        return exe
    windir = os.environ.get('WINDIR', r'C:\Windows')
    csc = None
    for fw in ('Framework64', 'Framework'):
        c = os.path.join(windir, 'Microsoft.NET', fw, 'v4.0.30319', 'csc.exe')
        if os.path.isfile(c):
            csc = c
            break
    if not csc:
        raise ToolError('The .NET Framework C# compiler (csc.exe) was not found; it is needed once to build '
                        'the fast LZSS helper.')
    src = os.path.join(DATA_DIR, 'vbf_lzss_%s.cs' % tag)
    with open(src, 'w', encoding='utf-8') as f:
        f.write(HELPER_CS)
    r = subprocess.run([csc, '/nologo', '/optimize+', '/platform:anycpu', '/out:' + exe, src],
                       capture_output=True, text=True, creationflags=_NO_WINDOW)
    if r.returncode != 0 or not os.path.isfile(exe):
        raise ToolError('Could not build the LZSS helper:\n' + r.stdout + r.stderr)
    return exe


def run_helper(mode, *paths):
    exe = ensure_helper()
    r = subprocess.run([exe, mode] + list(paths), capture_output=True, text=True, creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise ToolError('LZSS helper failed: ' + (r.stderr or r.stdout).strip())
    return r.stdout.strip()


def vbf_header_end(buf):
    i = buf.find(b'header')
    if i < 0 or not buf.lstrip().startswith(b'vbf_version'):
        raise ToolError('Not a VBF file (no "vbf_version"/"header" text at the start).')
    i = buf.find(b'{', i)
    depth = 0
    j = i
    n = len(buf)
    while j < n:
        c = buf[j:j + 1]
        if c == b'"':
            j = buf.find(b'"', j + 1)
            if j < 0:
                break
        elif c == b'/' and buf[j + 1:j + 2] == b'/':
            j = buf.find(b'\n', j)
            if j < 0:
                break
        elif c == b'{':
            depth += 1
        elif c == b'}':
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    raise ToolError('Could not find the end of the VBF header.')


def crc16(data):
    return binascii.crc_hqx(data, 0xFFFF)


def crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


class Vbf:

    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as f:
            raw = f.read()
        self.header_end = he = vbf_header_end(raw[:1 << 20])
        self.header = raw[:he]
        self.body_crc_ok = None
        m = re.search(rb'file_checksum\s*=\s*0x([0-9A-Fa-f]{8})', self.header)
        if m:
            self.body_crc_ok = int(m.group(1), 16) == crc32(raw[he:])
        m = re.search(rb'data_format_identifier\s*=\s*0x([0-9A-Fa-f]+)', self.header)
        self.data_format = int(m.group(1), 16) if m else 0
        self.signed = bool(re.search(rb'sw_signature|verification_block', self.header))
        self.blocks = []
        pos = he
        while pos + 8 <= len(raw):
            addr, ln = struct.unpack_from('>II', raw, pos)
            if pos + 8 + ln + 2 > len(raw):
                raise ToolError('The VBF is truncated or corrupt: block %d says it is %d bytes long but only %d '
                                'bytes remain in the file.' % (len(self.blocks), ln, len(raw) - pos - 8))
            self.blocks.append((addr, raw[pos + 8:pos + 8 + ln], struct.unpack_from('>H', raw, pos + 8 + ln)[0]))
            pos += 10 + ln
        if pos != len(raw) or not self.blocks:
            raise ToolError('Unexpected data layout in the VBF file.')

    def unpack(self, workdir, log):
        os.makedirs(workdir, exist_ok=True)
        out = []
        for n, (addr, comp, stored) in enumerate(self.blocks):
            dst = os.path.join(workdir, 'blk%d.bin' % n)
            if not os.path.isfile(dst + '.ok'):
                if self.data_format == 0x00:
                    with open(dst, 'wb') as f:
                        f.write(comp)
                elif self.data_format == 0x10:
                    tmp = dst + '.comp'
                    with open(tmp, 'wb') as f:
                        f.write(comp)
                    log('Decompressing block %d (%.1f MB)...' % (n, len(comp) / 1e6))
                    run_helper('d', tmp, dst)
                    os.remove(tmp)
                else:
                    raise ToolError('Unsupported data_format_identifier 0x%02X.' % self.data_format)
                with open(dst, 'rb') as f:
                    if crc16(f.read()) != stored:
                        raise ToolError('Block %d failed its CRC16 check after unpacking; the file is corrupt or '
                                        'uses a format this tool does not know.' % n)
                open(dst + '.ok', 'w').close()
            out.append(dst)
        return out


class FatEntry:
    __slots__ = ('path', 'name', 'isdir', 'cluster', 'size', 'entry_off')

    def __init__(self, path, name, isdir, cluster, size, entry_off):
        self.path, self.name, self.isdir, self.cluster, self.size, self.entry_off = path, name, isdir, cluster, size, entry_off


class Fat32:
    EOC = 0x0FFFFFFF

    def __init__(self, img):
        self.d = img
        d = img
        if len(d) < 512 or d[510:512] != b'\x55\xaa' or d[0x52:0x5A] != b'FAT32   ':
            raise ToolError('The payload is not a FAT32 image.')
        self.bps = struct.unpack_from('<H', d, 11)[0]
        self.spc = d[13]
        self.rsvd = struct.unpack_from('<H', d, 14)[0]
        self.nfat = d[16]
        tot16 = struct.unpack_from('<H', d, 19)[0]
        tot32 = struct.unpack_from('<I', d, 32)[0]
        self.totsec = tot16 or tot32
        self.fatsz = struct.unpack_from('<I', d, 36)[0]
        self.root = struct.unpack_from('<I', d, 44)[0]
        self.fsinfo = struct.unpack_from('<H', d, 48)[0]
        self.csz = self.bps * self.spc
        self.fat_off = self.rsvd * self.bps
        self.data_off = (self.rsvd + self.nfat * self.fatsz) * self.bps
        by_bpb = (self.totsec * self.bps - self.data_off) // self.csz
        by_len = (len(d) - self.data_off) // self.csz
        by_fat = self.fatsz * self.bps // 4 - 2
        self.ncl = min(by_bpb, by_len, by_fat)

    def fat_get(self, c):
        return struct.unpack_from('<I', self.d, self.fat_off + c * 4)[0] & 0x0FFFFFFF

    def fat_set(self, c, v):
        for k in range(self.nfat):
            off = self.fat_off + k * self.fatsz * self.bps + c * 4
            old = struct.unpack_from('<I', self.d, off)[0]
            struct.pack_into('<I', self.d, off, (old & 0xF0000000) | (v & 0x0FFFFFFF))

    def chain(self, c):
        out = []
        while 2 <= c < 0x0FFFFFF8:
            if c >= self.ncl + 2 or len(out) > self.ncl:
                raise ToolError('Corrupt FAT cluster chain.')
            out.append(c)
            c = self.fat_get(c)
        return out

    def coff(self, c):
        return self.data_off + (c - 2) * self.csz

    def free_clusters(self):
        a = array.array('I')
        a.frombytes(bytes(self.d[self.fat_off + 8:self.fat_off + (self.ncl + 2) * 4]))
        if sys.byteorder != 'little':
            a.byteswap()
        return [i + 2 for i, v in enumerate(a) if (v & 0x0FFFFFFF) == 0]

    def _fsinfo_adjust(self, delta):
        if not self.fsinfo:
            return
        o = self.fsinfo * self.bps
        if struct.unpack_from('<I', self.d, o)[0] != 0x41615252 or struct.unpack_from('<I', self.d, o + 484)[0] != 0x61417272:
            return
        free = struct.unpack_from('<I', self.d, o + 488)[0]
        if free != 0xFFFFFFFF:
            struct.pack_into('<I', self.d, o + 488, max(0, free + delta))
        struct.pack_into('<I', self.d, o + 492, 0xFFFFFFFF)

    def listdir(self, c, prefix=''):
        ch = self.chain(c)
        raw = b''.join(bytes(self.d[self.coff(x):self.coff(x) + self.csz]) for x in ch)
        lfn = []
        for i in range(0, len(raw), 32):
            e = raw[i:i + 32]
            if e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn = []
                continue
            attr = e[11]
            if attr & 0x3F == 0x0F:
                lfn.insert(0, e[1:11] + e[14:26] + e[28:32])
                continue
            if attr & 0x08:
                lfn = []
                continue
            if lfn:
                name = b''.join(lfn).decode('utf-16le', 'replace').split('\x00')[0]
            else:
                base = e[0:8].decode('latin1').rstrip()
                ext = e[8:11].decode('latin1').rstrip()
                name = base + ('.' + ext if ext else '')
            lfn = []
            if name in ('.', '..'):
                continue
            cl = (struct.unpack_from('<H', e, 20)[0] << 16) | struct.unpack_from('<H', e, 26)[0]
            size = struct.unpack_from('<I', e, 28)[0]
            off = self.coff(ch[i // self.csz]) + i % self.csz
            yield FatEntry(prefix + '/' + name, name, bool(attr & 0x10), cl, size, off)

    def walk(self, c=None, prefix='', depth=0):
        if depth > 32:
            return
        for e in self.listdir(self.root if c is None else c, prefix):
            yield e
            if e.isdir and e.cluster >= 2:
                yield from self.walk(e.cluster, e.path, depth + 1)

    def read_file(self, e):
        ch = self.chain(e.cluster) if e.size else []
        if len(ch) * self.csz < e.size:
            raise ToolError('Corrupt FAT: %s is shorter than its directory entry says.' % e.path)
        return b''.join(bytes(self.d[self.coff(x):self.coff(x) + self.csz]) for x in ch)[:e.size]

    def write_file(self, e, data):
        ch = self.chain(e.cluster) if e.cluster >= 2 else []
        need = max(1, -(-len(data) // self.csz))
        if need > len(ch):
            free = self.free_clusters()
            extra = need - len(ch)
            if len(free) < extra:
                raise ToolError('Not enough free space in the image for %s (needs %d more bytes, %d free).'
                                % (e.path, extra * self.csz, len(free) * self.csz))
            last = ch[-1] if ch else 0
            after = [c for c in free if c > last]
            new = (after + [c for c in free if c <= last])[:extra]
            for c in new:
                if ch:
                    self.fat_set(ch[-1], c)
                ch.append(c)
            self.fat_set(ch[-1], self.EOC)
            self._fsinfo_adjust(-extra)
        elif need < len(ch):
            for c in ch[need:]:
                self.fat_set(c, 0)
            self._fsinfo_adjust(len(ch) - need)
            ch = ch[:need]
            self.fat_set(ch[-1], self.EOC)
        data = bytes(data)
        for i, c in enumerate(ch):
            part = data[i * self.csz:(i + 1) * self.csz]
            self.d[self.coff(c):self.coff(c) + len(part)] = part
        if ch[0] != e.cluster:
            struct.pack_into('<H', self.d, e.entry_off + 20, ch[0] >> 16)
            struct.pack_into('<H', self.d, e.entry_off + 26, ch[0] & 0xFFFF)
            e.cluster = ch[0]
        struct.pack_into('<I', self.d, e.entry_off + 28, len(data))
        e.size = len(data)


class Iarc:

    def __init__(self, data):
        self.buf = bytearray(data)
        if len(data) < 44:
            raise ToolError('image.iarc is too small.')
        h = struct.unpack_from('<11I', data, 0)
        (self.hdr_size, self.version, self.nb, self.off_b, self.size_b, self.off_r, self.size_r,
         self.off_n, self.size_n, self.off_d, self.size_d) = h
        ok = (self.hdr_size == 0x2C and self.off_b == 0x2C and self.off_b + self.size_b == self.off_r
              and self.off_r + self.size_r == self.off_n and self.off_n + self.size_n == self.off_d
              and self.off_d + self.size_d == len(data) and self.size_r % 16 == 0)
        if not ok:
            raise ToolError('image.iarc has a layout this tool does not recognise (header %s).'
                            % ' '.join('%X' % x for x in h))
        self.count = self.size_r // 16
        self.recs = [list(struct.unpack_from('<4I', data, self.off_r + 16 * k)) for k in range(self.count)]
        self.names = []
        for r in self.recs:
            s = self.off_n + r[1]
            e = s
            while e + 1 < self.off_d and self.buf[e:e + 2] != b'\x00\x00':
                e += 2
            self.names.append(bytes(self.buf[s:e]).decode('utf-16le', 'replace'))
        order = sorted(range(self.count), key=lambda k: self.recs[k][2])
        for a, b in zip(order, order[1:]):
            if self.recs[a][2] + self.recs[a][3] > self.recs[b][2]:
                raise ToolError('image.iarc has overlapping entries; refusing to edit it.')
        if order and self.recs[order[-1]][2] + self.recs[order[-1]][3] > self.size_d:
            raise ToolError('image.iarc entry runs past the end of the archive.')

    def get(self, k):
        t, no, do, sz = self.recs[k]
        return bytes(self.buf[self.off_d + do:self.off_d + do + sz])

    def put(self, k, blob):
        if len(blob) != self.recs[k][3]:
            raise ToolError('Internal error: replacement is not the same length as the original.')
        start = self.off_d + self.recs[k][2]
        self.buf[start:start + len(blob)] = blob

    def _order(self):
        return sorted(range(self.count), key=lambda k: self.recs[k][2])

    def rebuild(self, blobs, min_len=0, order=None):
        data = bytearray()
        new = {}
        for k in (self._order() if order is None else order):
            while len(data) % 4:
                data.append(0)
            b = blobs[k] if k in blobs else self.get(k)
            new[k] = (len(data), len(b))
            data += b
        if self.off_d + len(data) < min_len:
            data += b'\x00' * (min_len - self.off_d - len(data))
        self.buf = self.buf[:self.off_d] + data
        self.size_d = len(data)
        struct.pack_into('<I', self.buf, 40, self.size_d)
        for k, (do, sz) in new.items():
            self.recs[k][2], self.recs[k][3] = do, sz
            struct.pack_into('<4I', self.buf, self.off_r + 16 * k, *self.recs[k])


def image_dims(blob):
    if blob[:8] == b'\x89PNG\r\n\x1a\n' and blob[12:16] == b'IHDR':
        return struct.unpack_from('>II', blob, 16)
    if Image is None:
        return None
    try:
        with Image.open(io.BytesIO(blob)) as im:
            return im.size
    except Exception:
        return None


def _has_alpha(im):
    return im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info)


def prepare_replacement(src_path, orig_blob, name, resize=True):
    if Image is None:
        raise ToolError('Pillow is required: pip install pillow')
    with open(src_path, 'rb') as f:
        src_bytes = f.read()
    if src_bytes == orig_blob:
        return None, 'identical'
    try:
        orig = Image.open(io.BytesIO(orig_blob))
        orig.load()
    except Exception as ex:
        raise ToolError('Original image %s could not be decoded (%s).' % (name, ex))
    try:
        new = Image.open(io.BytesIO(src_bytes))
        new.load()
    except Exception as ex:
        raise ToolError('%s is not a readable image (%s).' % (os.path.basename(src_path), ex))
    notes = []
    new = new.convert('RGBA')
    if new.size != orig.size:
        if resize:
            notes.append('resized %dx%d -> %dx%d' % (new.size + orig.size))
            new = new.resize(orig.size, Image.LANCZOS)
        else:
            notes.append('SIZE DIFFERS %dx%d vs original %dx%d' % (new.size + orig.size))
    if new.size == orig.size and new.tobytes() == orig.convert('RGBA').tobytes():
        return None, 'identical pixels'
    ext = os.path.splitext(name)[1].lower()
    bio = io.BytesIO()
    if ext == '.png':
        (new if _has_alpha(orig) or new.getextrema()[3][0] < 255 else new.convert('RGB')).save(bio, 'PNG', optimize=True)
    elif ext in ('.jpg', '.jpeg'):
        new.convert('RGB').save(bio, 'JPEG', quality=92)
    elif ext == '.bmp':
        new.convert('RGBA' if orig.mode == 'RGBA' else 'RGB').save(bio, 'BMP')
    elif ext == '.gif':
        new.save(bio, 'GIF')
    else:
        raise ToolError('Unsupported image type for %s.' % name)
    return bio.getvalue(), ', '.join(notes) or 'ok'


BRIGHTNESS = [('100%', 1.0), ('80%', 0.8), ('60%', 0.6), ('45%', 0.45), ('30%', 0.3)]


def background_blob(src_path, size, brightness=1.0):
    if Image is None:
        raise ToolError('Pillow is required: pip install pillow')
    try:
        im = Image.open(src_path)
        im.load()
        im = ImageOps.exif_transpose(im).convert('RGBA')
    except Exception as ex:
        raise ToolError('%s is not a readable image (%s).' % (os.path.basename(src_path), ex))
    flat = Image.new('RGBA', im.size, (0, 0, 0, 255))
    flat.alpha_composite(im)
    out = ImageOps.fit(flat.convert('RGB'), size, Image.LANCZOS)
    if brightness < 1.0:
        out = out.point(_lut(lambda x: int(round(x * brightness))) * 3)
    bio = io.BytesIO()
    out.save(bio, 'PNG', optimize=True)
    return out, bio.getvalue()


def background_blobs(src_path, size, brightness=1.0):
    out, blob = background_blob(src_path, size, brightness)
    yield blob
    colours = out.getcolors(16)
    if colours:
        bio = io.BytesIO()
        out.quantize(len(colours)).save(bio, 'PNG', optimize=True)
        yield bio.getvalue()


PNG_SIG = b'\x89PNG\r\n\x1a\n'
FIT_VERSION = b'fit-2'
PNG_MODES = {6: 'RGBA', 2: 'RGB', 4: 'LA', 0: 'L'}
FIT_MAX_PIXELS = 250000
FIT_SMALL = 40000
SOFTEN_MAX = 8
_ZQUICK = [(9, 15, 9, 0), (9, 15, 9, 1), (9, 15, 8, 0)]
_ZPARAMS = [(lv, wb, mem, st) for st in (0, 1, 2, 3, 4) for lv in (9, 8, 7, 6, 5, 4, 3, 2, 1)
            for mem in (9, 8, 7, 6, 5) for wb in (15, 13, 11, 9)]


def _png_chunk(typ, data):
    return struct.pack('>I', len(data)) + typ + data + struct.pack('>I', zlib.crc32(typ + data) & 0xFFFFFFFF)


def _png_parse(blob):
    out, p = [], 8
    while p + 12 <= len(blob):
        n = struct.unpack_from('>I', blob, p)[0]
        out.append((blob[p + 4:p + 8], blob[p + 8:p + 8 + n]))
        p += 12 + n
    return out if p == len(blob) else None


def png_unsqueeze_text(blob):
    if blob[:8] != PNG_SIG:
        return None
    out, p, changed = bytearray(blob[:8]), 8, False
    while p + 12 <= len(blob):
        n = struct.unpack_from('>I', blob, p)[0]
        typ, data = blob[p + 4:p + 8], blob[p + 8:p + 8 + n]
        piece = blob[p:p + 12 + n]
        if typ == b'iTXt':
            try:
                kw, rest = data.split(b'\x00', 1)
                flag, method = rest[0], rest[1]
                lang, rest = rest[2:].split(b'\x00', 1)
                tr, text = rest.split(b'\x00', 1)
                if flag == 1 and method == 0:
                    piece = _png_chunk(typ, kw + b'\x00\x00\x00' + lang + b'\x00' + tr + b'\x00' + zlib.decompress(text))
                    changed = True
            except Exception:
                pass
        out += piece
        p += 12 + n
    return bytes(out) if changed and p == len(blob) else None


def _png_text_pad(n):
    kw = b'Software'[:min(8, n - 13)]
    return _png_chunk(b'tEXt', kw + b'\x00' + b' ' * (n - 13 - len(kw)))


def _zstream(data, level=9, wbits=15, mem=9, strat=0):
    c = zlib.compressobj(level, zlib.DEFLATED, wbits, mem, strat)
    return c.compress(data) + c.flush()


def _zquick(data):
    return min(len(_zstream(data, *p)) for p in _ZQUICK)


_LEN_BASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
_LEN_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
_DIST_BASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073,
              4097, 6145, 8193, 12289, 16385, 24577]
_DIST_EXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]


def _fixed_tokens(body):
    n = int.from_bytes(body, 'little')
    if n & 7 != 3:
        return None
    pos, total = 3, len(body) * 8
    out, size = [], 0

    def code(width):
        nonlocal pos
        v = 0
        for _ in range(width):
            v = (v << 1) | ((n >> pos) & 1)
            pos += 1
        return v

    def bits(width):
        nonlocal pos
        v = (n >> pos) & ((1 << width) - 1)
        pos += width
        return v

    while pos + 7 <= total:
        c = code(7)
        if c <= 0x17:
            sym = 256 + c
        else:
            c = (c << 1) | code(1)
            if 0x30 <= c <= 0xBF:
                sym = c - 0x30
            elif 0xC0 <= c <= 0xC7:
                sym = 280 + c - 0xC0
            else:
                c = (c << 1) | code(1)
                sym = 144 + c - 0x190
        if sym == 256:
            return (out, size) if total - pos < 8 else None
        if sym < 256:
            out.append((sym,))
            size += 1
            continue
        if sym > 285:
            return None
        length = _LEN_BASE[sym - 257] + bits(_LEN_EXTRA[sym - 257])
        d = code(5)
        if d > 29:
            return None
        dist = _DIST_BASE[d] + bits(_DIST_EXTRA[d])
        out.append((length, dist))
        size += length
    return None


def _fixed_cost(tok):
    if len(tok) == 1:
        return 8 if tok[0] < 144 else 9
    sym = max(i for i, b in enumerate(_LEN_BASE) if b <= tok[0])
    d = max(i for i, b in enumerate(_DIST_BASE) if b <= tok[1])
    return (7 if sym + 257 < 280 else 8) + _LEN_EXTRA[sym] + 5 + _DIST_EXTRA[d]


def _fixed_write(tokens):
    acc, pos = 3, 3

    def code(v, width):
        nonlocal acc, pos
        for i in range(width - 1, -1, -1):
            acc |= ((v >> i) & 1) << pos
            pos += 1

    def bits(v, width):
        nonlocal acc, pos
        acc |= v << pos
        pos += width

    for tok in tokens:
        if len(tok) == 1:
            if tok[0] < 144:
                code(0x30 + tok[0], 8)
            else:
                code(0x190 + tok[0] - 144, 9)
            continue
        sym = max(i for i, b in enumerate(_LEN_BASE) if b <= tok[0])
        if sym + 257 < 280:
            code(sym + 1, 7)
        else:
            code(0xC0 + sym + 257 - 280, 8)
        bits(tok[0] - _LEN_BASE[sym], _LEN_EXTRA[sym])
        d = max(i for i, b in enumerate(_DIST_BASE) if b <= tok[1])
        code(d, 5)
        bits(tok[1] - _DIST_BASE[d], _DIST_EXTRA[d])
    code(0, 7)
    return acc.to_bytes((pos + 7) // 8, 'little')


def _zpad_fixed(z, gap, data):
    parsed = _fixed_tokens(z[2:-4])
    if parsed is None or parsed[1] != len(data):
        return None
    tokens = parsed[0]
    want = len(z) + gap
    at, options = 0, []
    for i, tok in enumerate(tokens):
        if len(tok) == 2:
            for k in (1, 2, 3):
                if tok[0] - k >= 3:
                    lits = [(b,) for b in data[at:at + k]]
                    grow = sum(_fixed_cost(t) for t in lits) + _fixed_cost((tok[0] - k, tok[1])) - _fixed_cost(tok)
                    if grow > 0:
                        options.append((grow, i, lits + [(tok[0] - k, tok[1])]))
            at += tok[0]
        else:
            at += 1
    options.sort(key=lambda o: (o[0], o[1]))
    base = sum(_fixed_cost(t) for t in tokens) + 10

    def attempt(chosen):
        new = list(tokens)
        for grow, i, repl in sorted(chosen, key=lambda o: -o[1]):
            new[i:i + 1] = repl
        out = z[:2] + _fixed_write(new) + z[-4:]
        try:
            return out if len(out) == want and zlib.decompress(out) == data else None
        except zlib.error:
            return None

    lo, hi = (want - 6) * 8 - 7, (want - 6) * 8
    picked, used, bitsnow = [], set(), base
    for grow, i, repl in sorted(options, key=lambda o: (-o[0], o[1])):
        if i not in used and bitsnow + grow <= hi - 8:
            picked.append((grow, i, repl))
            used.add(i)
            bitsnow += grow
    for grow, i, repl in options:
        if i not in used and lo <= bitsnow + grow <= hi:
            return attempt(picked + [(grow, i, repl)])
    if lo <= bitsnow <= hi:
        return attempt(picked)
    for a in options:
        if a[1] in used:
            continue
        for b in options:
            if b[1] not in used and b[1] != a[1] and lo <= bitsnow + a[0] + b[0] <= hi:
                return attempt(picked + [a, b])
    return None


def _dyn_spare(n):
    hlit, hdist, hclen = ((n >> 3) & 31) + 257, ((n >> 8) & 31) + 1, ((n >> 13) & 15) + 4
    order = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)
    cl = [0] * 19
    for i in range(hclen):
        cl[order[i]] = (n >> (17 + 3 * i)) & 7
    if not cl[0] or hdist >= 30:
        return None
    codes, code = {}, 0
    for width in range(1, 8):
        for sym in range(19):
            if cl[sym] == width:
                codes[(width, code)] = sym
                code += 1
        code <<= 1
    pos, got = 17 + 3 * hclen, 0
    while got < hlit + hdist:
        code = width = 0
        while True:
            code = (code << 1) | ((n >> pos) & 1)
            pos += 1
            width += 1
            if (width, code) in codes:
                sym = codes[(width, code)]
                break
            if width > 7:
                return None
        if sym < 16:
            got += 1
        elif sym == 16:
            got += 3 + ((n >> pos) & 3)
            pos += 2
        elif sym == 17:
            got += 3 + ((n >> pos) & 7)
            pos += 3
        else:
            got += 11 + ((n >> pos) & 127)
            pos += 7
    if got != hlit + hdist:
        return None
    width, code = [wc for wc, sym in codes.items() if sym == 0][0]
    return pos, width, int(format(code, '0%db' % width)[::-1], 2), 30 - hdist


def _zpad(z, gap, data):
    q = _zpad_fixed(z, gap, data)
    if q is not None:
        return q
    body = z[2:-4]
    n = int.from_bytes(body, 'little')
    bases = [(n, 0)]
    if (n >> 1) & 3 == 2:
        hclen = (n >> 13) & 15
        pos = 17 + 3 * (hclen + 4)
        for a in range(1, 16 - hclen):
            m = (n & ((1 << pos) - 1) & ~(15 << 13)) | ((hclen + a) << 13) | ((n >> pos) << (pos + 3 * a))
            bases.append((m, 3 * a))
        more = _dyn_spare(n)
        if more:
            end, width, zero, room = more
            hdist = (n >> 8) & 31
            for c in range(1, min(room, 8) + 1):
                m = (n & ((1 << end) - 1) & ~(31 << 8)) | ((hdist + c) << 8) | ((n >> end) << (end + width * c))
                for i in range(c):
                    m |= zero << (end + width * i)
                bases.append((m, width * c))
    for k in range(4):
        for base, more in bases:
            bits = 10 * k + more
            whole = (bits + 7) // 8
            for less in ((0, 1) if bits else (0,)):
                j, rem = divmod(gap - whole + less, 5)
                if rem or j < 0:
                    continue
                m = base << (10 * k)
                for i in range(k):
                    m |= 2 << (10 * i)
                ln = len(body) + whole - less
                if m >> (8 * ln):
                    continue
                out = z[:2] + b'\x00\x00\x00\xff\xff' * j + m.to_bytes(ln, 'little') + z[-4:]
                try:
                    if zlib.decompress(out) == data:
                        return out
                except zlib.error:
                    pass
    return None


def _png_filter_rows(raw, w, h, bpp):
    stride = w * bpp
    rows, prev = [], bytes(stride)
    for y in range(h):
        row = raw[y * stride:(y + 1) * stride]
        left = bytes(bpp) + row[:-bpp]
        ul = bytes(bpp) + prev[:-bpp]
        paeth = bytearray(stride)
        for i in range(stride):
            a, b, c = left[i], prev[i], ul[i]
            pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
            paeth[i] = (row[i] - (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append((b'\x00' + row,
                     b'\x01' + bytes((x - a) & 255 for x, a in zip(row, left)),
                     b'\x02' + bytes((x - b) & 255 for x, b in zip(row, prev)),
                     b'\x03' + bytes((x - ((a + b) >> 1)) & 255 for x, a, b in zip(row, left, prev)),
                     b'\x04' + bytes(paeth)))
        prev = row
    return rows


def _png_join(rows, choice):
    return b''.join(rows[y][ft] for y, ft in enumerate(choice))


def _png_soften(new, old, w, h, bpp, filters, delta, runs, hide=None):
    stride = w * bpp
    out = bytearray(new)
    if hide and bpp == 4:
        for i in range(0, len(out), 4):
            if out[i + 3] == 0:
                if hide == 'zero':
                    out[i:i + 3] = b'\x00\x00\x00'
                elif hide == 'left':
                    if i % stride:
                        out[i:i + 3] = out[i - 4:i - 1]
                    elif i:
                        out[i:i + 3] = out[i - stride:i - stride + 3]
                else:
                    out[i:i + 3] = hide
        new = bytes(out)
    count = {}
    last = [None] * bpp
    for y in range(h):
        ft = filters[y]
        for x in range(w):
            i = y * stride + x * bpp
            free = delta and (bpp == 3 or new[i + 3] > 0) and new[i:i + 3] != old[i:i + 3]
            for c in range(bpp):
                j = i + c
                a = out[j - bpp] if x else 0
                b = out[j - stride] if y else 0
                ul = out[j - stride - bpp] if x and y else 0
                if ft == 0:
                    pred = 0
                elif ft == 1:
                    pred = a
                elif ft == 2:
                    pred = b
                elif ft == 3:
                    pred = (a + b) >> 1
                else:
                    pa, pb, pc = abs(b - ul), abs(a - ul), abs(a + b - 2 * ul)
                    pred = a if pa <= pb and pa <= pc else b if pb <= pc else ul
                v = new[j]
                if free and c < 3:
                    best = None
                    for d in range(-delta, delta + 1):
                        nv = v + d
                        if 0 <= nv <= 255:
                            r = (nv - pred) & 255
                            score = (count.get(r, 0) + (3 if runs and r == last[c] else 0) + (2 if r == 0 else 0), -abs(d))
                            if best is None or score > best[0]:
                                best = (score, nv)
                    v = out[j] = best[1]
                r = (v - pred) & 255
                count[r] = count.get(r, 0) + 1
                last[c] = r
    return bytes(out)


class _Fitted(Exception):
    pass


_ZFLUSH = [m for m in (getattr(zlib, 'Z_BLOCK', None), zlib.Z_PARTIAL_FLUSH) if m is not None]


def _zsplit(data, cuts, params):
    c = zlib.compressobj(params[0], zlib.DEFLATED, params[1], params[2], params[3])
    out, at = [], 0
    for pos, mode in cuts:
        out.append(c.compress(data[at:pos]))
        out.append(c.flush(mode))
        at = pos
    out.append(c.compress(data[at:]))
    out.append(c.flush())
    return b''.join(out)


def _fit_stream(datas, need, rows=None, climb_from=None, quick=False):
    near, far, seen = [], [], set()
    state = {'min': None}
    small = rows is not None

    def add(z, d, params=None):
        n = len(z)
        if state['min'] is None or n < state['min']:
            state['min'] = n
        if n == need:
            raise _Fitted(z, 0)
        if n < need and z not in seen:
            seen.add(z)
            (far if n <= need - 14 else near).append((n, z, d, params))

    def text():
        if far:
            n, z, d, params = min(far, key=lambda f: f[0])
            raise _Fitted(z, need - n)

    try:
        ranked = sorted(datas, key=_zquick)
        if small:
            for d in ranked[:3]:
                for p in _ZPARAMS[:48]:
                    add(_zstream(d, *p), d, p)
        else:
            for d in ranked:
                for st in (0, 1, 2, 3):
                    for mem in (9, 8):
                        add(_zstream(d, 9, 15, mem, st), d, (9, 15, mem, st))
        text()
        if quick or state['min'] > need + need // 3 + 64:
            return None, 0, state['min']
        cur = None
        if small and state['min'] > need:
            h = len(rows)
            cur = list(climb_from)
            size = len(_zstream(_png_join(rows, cur)))
            for _ in range(2):
                better = False
                for y in range(h):
                    for ft in range(5):
                        if ft != cur[y]:
                            trial = cur[:y] + [ft] + cur[y + 1:]
                            n = len(_zstream(_png_join(rows, trial)))
                            if n < size:
                                cur, size, better = trial, n, True
                if not better:
                    break
            d = _png_join(rows, cur)
            for p in _ZPARAMS[:48]:
                add(_zstream(d, *p), d, p)
            text()
        if state['min'] > need and zopfli_zlib is not None and len(ranked[0]) <= 600000:
            first = _png_join(rows, cur) if cur is not None else ranked[0]
            plan = [(first, 15)]
            if small:
                plan += [(first, 60), (first, 200)] + [(d, 60) for d in ranked[:2]]
            elif len(first) <= 60000:
                plan += [(d, 15) for d in ranked[1:3]]
            for d, it in plan:
                try:
                    z = zopfli_zlib.compress(d, numiterations=it)
                except Exception:
                    break
                add(z, d)
                text()
                if small and state['min'] < need:
                    break
        if state['min'] > need:
            return None, 0, state['min']
        if not small:
            for d in ranked[:2]:
                for lv in range(8, 0, -1):
                    for mem in (9, 8, 6):
                        add(_zstream(d, lv, 15, mem, 0), d, (lv, 15, mem, 0))
                text()
        rnd = random.Random(need * 131 + len(ranked[0]))
        for n, z, d, params in sorted((x for x in near if x[3]), key=lambda x: -x[0])[:3]:
            gap = need - n
            for _ in range(250 if small else 12):
                cuts = sorted(rnd.sample(range(1, len(d)), rnd.randint(1, max(1, min(gap, 6)))))
                add(_zsplit(d, [(pos, rnd.choice(_ZFLUSH)) for pos in cuts], params), d)
        text()
        for n, z, d, params in sorted(near, key=lambda x: -x[0]):
            q = _zpad(z, need - n, d)
            if q is not None:
                raise _Fitted(q, 0)
        if small and zopfli_zlib is not None:
            for n, z, d, params in [x for x in near if not x[3]][:2]:
                for it, split in ((5, 1), (10, 1), (25, 1), (3, 1), (2, 1), (1, 1), (15, 0), (5, 0), (1, 0), (40, 1)):
                    try:
                        zz = zopfli_zlib.compress(d, numiterations=it, blocksplitting=split)
                    except Exception:
                        break
                    if zz not in seen and len(zz) < need:
                        add(zz, d)
                        q = _zpad(zz, need - len(zz), d)
                        if q is not None:
                            raise _Fitted(q, 0)
    except _Fitted as ex:
        return ex.args[0], ex.args[1], state['min']
    return None, 0, state['min']


def _png_own(blob, target):
    ch = _png_parse(blob)
    if not ch or len(blob) > target:
        return None
    idx = [n for n, c in enumerate(ch) if c[0] == b'IDAT']
    if not idx:
        return None
    head = PNG_SIG + b''.join(_png_chunk(t, d) for t, d in ch[:idx[0]])
    tail = b''.join(_png_chunk(t, d) for t, d in ch[idx[-1] + 1:])
    try:
        data = zlib.decompress(b''.join(d for t, d in ch if t == b'IDAT'))
    except zlib.error:
        return None
    z, pad, _ = _fit_stream([data], target - len(head) - 12 - len(tail))
    if z is None:
        return None
    return head + (_png_text_pad(pad) if pad else b'') + _png_chunk(b'IDAT', z) + tail


def png_fit(blob, orig, soften=False):
    target = len(orig)
    if len(blob) == target:
        return blob, 0, 0
    if blob[:8] != PNG_SIG or orig[:8] != PNG_SIG or Image is None or len(blob) > 3 * target + 4096:
        return None, 0, len(blob) - target if len(blob) > target else None
    if len(blob) <= target - 14:
        ch = _png_parse(blob)
        if ch:
            p = 8
            while blob[p + 4:p + 8] != b'IDAT' and p + 12 <= len(blob):
                p += 12 + struct.unpack_from('>I', blob, p)[0]
            if blob[p + 4:p + 8] == b'IDAT':
                return blob[:p] + _png_text_pad(target - len(blob)) + blob[p:], 0, 0
    oc = _png_parse(orig)
    plan = None
    if oc and oc[0][0] == b'IHDR' and len(oc[0][1]) == 13:
        w, h, bd, ct, cm, fm, il = struct.unpack('>IIBBBBB', oc[0][1])
        if bd == 8 and ct in PNG_MODES and not il and w * h <= FIT_MAX_PIXELS:
            try:
                rgba = Image.open(io.BytesIO(blob)).convert('RGBA')
                mode = PNG_MODES[ct]
                conv = rgba.convert(mode)
                if rgba.size == (w, h) and conv.convert('RGBA').tobytes() == rgba.tobytes():
                    plan = (conv.tobytes(), mode, w, h, len(mode))
            except Exception:
                plan = None
    if plan is None:
        own = _png_own(blob, target)
        return own, 0, None if own is not None or len(blob) <= target else len(blob) - target
    raw, mode, w, h, bpp = plan
    stride = w * bpp
    head = PNG_SIG + _png_chunk(b'IHDR', oc[0][1])
    tail = _png_chunk(b'IEND', b'')
    need = target - len(head) - 12 - len(tail)
    kept = None
    try:
        idat = zlib.decompress(b''.join(d for t, d in oc if t == b'IDAT'))
        if len(idat) == h * (stride + 1):
            kept = [idat[y * (stride + 1)] for y in range(h)]
            if max(kept) > 4:
                kept = None
    except Exception:
        kept = None
    small = h * (stride + 1) <= FIT_SMALL

    def encode(pixels, quick=False):
        rows = _png_filter_rows(pixels, w, h, bpp)
        choices = [[ft] * h for ft in range(5)]
        choices.append([min(range(5), key=lambda ft, r=r: sum(min(x, 256 - x) for x in r[ft][1:])) for r in rows])
        if kept:
            choices.append(kept)
        datas = [_png_join(rows, c) for c in choices]
        start = choices[min(range(len(choices)), key=lambda n: _zquick(datas[n]))]
        z, pad, least = _fit_stream(datas, need, rows if small else None, start, quick)
        if z is None:
            return None, least
        out = head + (_png_text_pad(pad) if pad else b'') + _png_chunk(b'IDAT', z) + tail
        try:
            ok = len(out) == target and Image.open(io.BytesIO(out)).convert(mode).tobytes() == pixels
        except Exception:
            ok = False
        return (out if ok else None), least

    out, least = encode(raw)
    if out is not None:
        return out, 0, 0
    over = None if least is None else least - need
    if small and over is not None and over < 0:
        hidden = [i for i in range(0, len(raw), bpp) if raw[i + 3] == 0] if mode == 'RGBA' else []
        rnd = random.Random(len(raw) * 31 + need)
        rnd.shuffle(hidden)
        for i in hidden[:12]:
            for c, v in ((0, 1), (2, 1)):
                px = bytearray(raw)
                px[i + c] = (px[i + c] + v) & 255
                out, _ = encode(bytes(px), True)
                if out is not None:
                    return out, 0, 0
    if not (soften and small and mode in ('RGBA', 'RGB') and over is not None and over > 0):
        return None, 0, over
    try:
        old = Image.open(io.BytesIO(orig)).convert(mode).tobytes()
    except Exception:
        return None, 0, over
    plans = [[4] * h, [1] * h, [2] * h, [0] * h] + ([kept] if kept else [])
    hides = [None]
    if mode == 'RGBA':
        seen = {}
        for i in range(0, len(raw), 4):
            if raw[i + 3]:
                seen[raw[i:i + 3]] = seen.get(raw[i:i + 3], 0) + 1
        hides += ['zero', 'left'] + ([max(seen, key=lambda c: (seen[c], c))] if seen else [])
    for delta in range(0 if len(hides) > 1 else 1, SOFTEN_MAX + 1):
        seen, variants = {raw}, []
        for hide in hides:
            for filters in plans:
                for runs in ((True, False) if delta else (True,)):
                    px = _png_soften(raw, old, w, h, bpp, filters, delta, runs, hide)
                    if px not in seen:
                        seen.add(px)
                        variants.append((min(_zquick(_png_join(_png_filter_rows(px, w, h, bpp), [ft] * h))
                                             for ft in (0, 1, 4)), px))
        variants.sort(key=lambda v: v[0])
        for size, px in variants[:5]:
            if size > need + need // 12 + 4:
                break
            out, _ = encode(px)
            if out is not None:
                return out, delta and max(abs(a - b) for i in range(0, len(raw), bpp) if bpp == 3 or raw[i + 3]
                                          for a, b in zip(px[i:i + 3], raw[i:i + 3])), 0
    return None, 0, over


COLOUR_HUES = [('Red', 0), ('Orange', 24), ('Amber', 40), ('Yellow', 54), ('Lime', 84), ('Green', 120),
               ('Emerald', 150), ('Teal', 172), ('Cyan', 188), ('Sky Blue', 205), ('Blue', 224), ('Indigo', 248),
               ('Purple', 275), ('Magenta', 300), ('Pink', 325), ('Rose', 345)]
COLOUR_SHADES = [('Dark', (1.0, 1.0, 0.62)), ('', (1.0, 1.0, 1.0)), ('Light', (0.55, 0.75, 1.0))]
COLOUR_NEUTRALS = [('White', (0.0, 0.6, 1.0)), ('Silver', (0.0, 1.0, 0.85)), ('Grey', (0.0, 1.0, 0.55))]
ACCENT_EXCLUDE = ('redbtn', 'grnbtn', 'recbtn', 'weather', 'adblue')
ACCENT_BAND = 18


def colour_presets():
    out = []
    for name, hue in COLOUR_HUES:
        for shade, p in COLOUR_SHADES:
            out.append((name + (' - ' + shade if shade else ''), hue, p))
    for name, p in COLOUR_NEUTRALS:
        out.append((name, 0, p))
    return out


def preset_rgb(hue, p):
    sm, vg, vm = p
    rgb = colorsys.hsv_to_rgb(hue / 360.0, min(1.0, 0.95 * sm), min(1.0, (0.85 ** vg) * vm))
    return tuple(int(round(c * 255)) for c in rgb)


def _lut(fn):
    return [fn(i) for i in range(256)]


def _hsva(blob):
    im = Image.open(io.BytesIO(blob))
    im.load()
    return _hsva_im(im)


def _hsva_im(im):
    rgba = im.convert('RGBA')
    rgb = rgba.convert('RGB')
    h, sat, v = rgb.convert('HSV').split()
    return im, rgb, h, sat, v, rgba.getchannel('A')


def _all_of(pairs):
    m = None
    for ch, thr in pairs:
        t = ch.point(_lut(lambda x, t=thr: 255 if x > t else 0))
        m = t if m is None else ImageChops.darker(m, t)
    return m


def accent_histogram(blob):
    im, rgb, h, sat, v, a = _hsva(blob)
    return h.histogram(_all_of(((sat, 89), (v, 64), (a, 25))))


def band_mask(h, sat, v, a, centre, hidden=False):
    inband = h.point(_lut(lambda x: 255 if min((x - centre) % 256, (centre - x) % 256) <= ACCENT_BAND else 0))
    return ImageChops.darker(inband, _all_of(((sat, 51), (v, 20)) + (() if hidden else ((a, 0),))))


def accent_pixels(blob, centre):
    im, rgb, h, sat, v, a = _hsva(blob)
    return band_mask(h, sat, v, a, centre).histogram()[255]


def _recolour(parts, centre, hue, p, shift=None):
    sm, vg, vm = p
    im, rgb, h, sat, v, a = parts
    if band_mask(h, sat, v, a, centre).getbbox() is None:
        return None
    m = band_mask(h, sat, v, a, centre, True)
    target = int(round(hue / 360.0 * 256)) % 256
    nh = h.point(_lut(lambda x: (target + ((x - centre + 128) % 256 - 128)) % 256))
    ns = sat.point(_lut(lambda x: max(0, min(255, int(round(x * sm))))))
    nv = v.point(_lut(lambda x: max(0, min(255, int(round(((x / 255.0) ** vg) * vm * 255))))))
    new = Image.merge('HSV', (nh, ns, nv)).convert('RGB')
    if shift and any(shift):
        new = Image.merge('RGB', [c.point(_lut(lambda x, d=d: max(0, min(255, x + d))))
                                  for c, d in zip(new.split(), shift)])
    out = Image.composite(new, rgb, m)
    if _has_alpha(im) or a.getextrema()[0] < 255:
        out.putalpha(a)
    return out


def _recolour_palette(blob, centre, hue, p, shift=None):
    plte = trns = None
    pos = 8
    while pos + 12 <= len(blob):
        n = struct.unpack_from('>I', blob, pos)[0]
        typ = blob[pos + 4:pos + 8]
        if typ == b'PLTE':
            plte = (pos, n)
        elif typ == b'tRNS':
            trns = blob[pos + 8:pos + 8 + n]
        elif typ == b'IDAT':
            break
        pos += 12 + n
    if plte is None or plte[1] % 3 or not plte[1]:
        return False
    pos, n = plte
    old = blob[pos + 8:pos + 8 + n]
    alpha = (trns or b'') + b'\xff' * (n // 3)
    px = b''.join(old[i * 3:i * 3 + 3] + alpha[i:i + 1] for i in range(n // 3))
    bio = io.BytesIO()
    Image.frombytes('RGBA', (n // 3, 1), px).save(bio, 'PNG')
    out = _recolour(_hsva(bio.getvalue()), centre, hue, p, shift)
    if out is None:
        return None
    new = out.convert('RGB').tobytes()
    if len(new) != n:
        return False
    return blob[:pos] + _png_chunk(b'PLTE', new) + blob[pos + 12 + n:]


def recolour_blob(blob, centre, hue, p, shift=None):
    if blob[:8] == PNG_SIG and len(blob) > 33 and blob[25] == 3 and blob[24] <= 8:
        pal = _recolour_palette(blob, centre, hue, p, shift)
        if pal is not False:
            return pal
    out = _recolour(_hsva(blob), centre, hue, p, shift)
    if out is None:
        return None
    bio = io.BytesIO()
    out.save(bio, 'PNG', optimize=True)
    return bio.getvalue()


def accent_colours(blob, centre, min_alpha):
    im, rgb, h, sat, v, a = _hsva(blob)
    m = ImageChops.darker(band_mask(h, sat, v, a, centre), a.point(_lut(lambda x: 255 if x > min_alpha else 0)))
    if m.getbbox() is None:
        return []
    cols = Image.composite(rgb, Image.new('RGB', rgb.size), m).getcolors(rgb.width * rgb.height)
    return [(n, c) for n, c in cols if c != (0, 0, 0)]


def custom_recipe(centre, ref, rgb):
    """Recolour settings that turn the reference accent colour `ref` into exactly `rgb`.

    The hue is moved and saturation/brightness are scaled so every other shade keeps its relation to the
    reference. The 8-bit HSV round trip can leave the reference a level or two off, so the last step is a small
    per-channel shift that lands it on the requested value."""
    rh, rs, rv = Image.new('RGB', (1, 1), tuple(ref)).convert('HSV').getpixel((0, 0))
    th, ts, tv = Image.new('RGB', (1, 1), tuple(rgb)).convert('HSV').getpixel((0, 0))
    hue = ((th - ((rh - centre + 128) % 256 - 128)) % 256) * 360.0 / 256
    p = (ts / float(max(rs, 1)), 1.0, tv / float(max(rv, 1)))
    got = _recolour(_hsva_im(Image.new('RGB', (1, 1), tuple(ref))), centre, hue, p)
    shift = tuple(t - g for t, g in zip(rgb, got.getpixel((0, 0))[:3])) if got else (0, 0, 0)
    return hue, p, shift


def parse_hex(text, short=True):
    t = text.strip().lstrip('#').strip()
    if short and re.fullmatch(r'[0-9A-Fa-f]{3}', t):
        t = ''.join(c * 2 for c in t)
    if not re.fullmatch(r'[0-9A-Fa-f]{6}', t):
        return None
    return tuple(int(t[i:i + 2], 16) for i in (0, 2, 4))


def hex_of(rgb):
    return '#%02X%02X%02X' % tuple(rgb)


class Session:
    def __init__(self, vbf_path, log=print):
        self.path = os.path.abspath(vbf_path)
        self.log = log
        self.replacements = {}
        self.mirror_loose = True

    def load(self):
        log = self.log
        log('Reading %s' % self.path)
        self.vbf = v = Vbf(self.path)
        if v.body_crc_ok is False:
            raise ToolError('The file checksum in the VBF header does not match its contents; the file is corrupt.')
        if v.signed:
            raise ToolError('This VBF carries a signature or verification block. A patched copy could not be '
                            're-signed and the unit would reject it, so this file is not supported.')
        st = os.stat(self.path)
        key = '%s_%d_%d' % (re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.basename(self.path))[:60], st.st_size, int(st.st_mtime))
        self.workdir = os.path.join(DATA_DIR, 'cache', key)
        paths = v.unpack(self.workdir, log)
        self.block_data = []
        self.img_block = None
        self.hdr_block = None
        for n, p in enumerate(paths):
            with open(p, 'rb') as f:
                d = f.read()
            self.block_data.append(d)
            if len(d) >= 512 and d[0x52:0x5A] == b'FAT32   ':
                self.img_block = n
            elif d.lstrip()[:11] == b'vbf_version':
                self.hdr_block = n
        if self.img_block is None:
            raise ToolError('No FAT32 application image was found in this VBF. This tool works on the head-unit '
                            '"OS"/application file (the large one), not on kernel or data files.')
        self.orig_img = self.block_data[self.img_block]
        self.orig_img_crc = crc32(self.orig_img)
        fat = Fat32(bytearray(self.orig_img))
        files = [e for e in fat.walk() if not e.isdir]
        arcs = [e for e in files if e.name.lower() == ARCHIVE_NAME]
        if not arcs:
            raise ToolError('%s was not found inside the image.' % ARCHIVE_NAME)
        self.arc_path = arcs[0].path
        arc = Iarc(fat.read_file(arcs[0]))
        self.names = arc.names
        self.orig_blobs = [arc.get(k) for k in range(arc.count)]
        self.loose = {}
        for e in files:
            if '/skins/' in e.path.lower():
                self.loose.setdefault(e.name.lower(), []).append(e.path)
        self.free_bytes = len(fat.free_clusters()) * fat.csz
        self._arc = arc
        bypath = {e.path: e for e in files}
        self._loose_info = {}
        self._loose_blob = {}
        self.loose_override = {}
        for paths in self.loose.values():
            for p in paths:
                self._loose_blob[p] = fat.read_file(bypath[p])
                self._loose_info[p] = (len(fat.chain(bypath[p].cluster)), image_dims(self._loose_blob[p]))
        log('Loaded: %d files in image, %d images in %s, %.1f MB free in the image.'
            % (len(files), arc.count, self.arc_path, self.free_bytes / 1e6))
        end, self.stock_layout = 0, True
        for k in range(arc.count):
            if arc.recs[k][2] != (end + 3) & ~3:
                self.stock_layout = False
                break
            end = arc.recs[k][2] + arc.recs[k][3]
        if not self.stock_layout:
            log('NOTE: the images in this file are not in their factory order, so it was patched by an earlier '
                'version of this tool that moved them. Choose Stock and patch to put everything back exactly, '
                'then recolour that file.')
        if zopfli_zlib is None:
            log('NOTE: the zopfli package is not installed (pip install zopfli). Without it some recoloured images '
                'cannot be packed into their original size and will be refused.')
        return self

    def folders(self):
        return sorted({n.split('\\')[0] for n in self.names if '\\' in n}, key=str.lower)

    def entries(self, folder=None, skin=None):
        out = []
        for k, n in enumerate(self.names):
            if folder and not n.lower().startswith(folder.lower().rstrip('\\') + '\\'):
                continue
            if skin:
                m = SKIN_RE.search(n)
                if (m.group(1) if m else 'none') != skin:
                    continue
            out.append(k)
        return sorted(out, key=lambda k: self.names[k].lower())

    def skins_present(self):
        seen = set()
        for n in self.names:
            m = SKIN_RE.search(n)
            if m:
                seen.add(m.group(1))
        return [(code, name) for code, name in SKINS if code in seen]

    def skin_accent(self, skin):
        cache = self.__dict__.setdefault('_accent', {})
        if skin in cache:
            return cache[skin]
        members = []
        for k, n in enumerate(self.names):
            m = SKIN_RE.search(n)
            if m and m.group(1) == skin and n.lower().endswith('.png') and not any(x in n.lower() for x in ACCENT_EXCLUDE):
                members.append(k)
        total = [0] * 256
        for k in members:
            try:
                total = [x + y for x, y in zip(total, accent_histogram(self.orig_blobs[k]))]
            except Exception:
                pass
        if not sum(total):
            cache[skin] = (None, [])
            return cache[skin]
        smooth = [sum(total[(i + d) % 256] for d in range(-8, 9)) for i in range(256)]
        centre = max(range(256), key=lambda i: smooth[i])
        cands = []
        for k in members:
            try:
                c = accent_pixels(self.orig_blobs[k], centre)
            except Exception:
                c = 0
            if c:
                cands.append((c, k))
        cands.sort(reverse=True)
        cache[skin] = (centre, [k for c, k in cands])
        return cache[skin]

    def skin_reference(self, skin):
        """The skin's main accent shade: the brightest of the colours that make up a real share of it."""
        cache = self.__dict__.setdefault('_reference', {})
        if skin in cache:
            return cache[skin]
        centre, cands = self.skin_accent(skin)
        ref = None
        if centre is not None:
            for min_alpha in (128, 0):
                count = {}
                for k in cands:
                    try:
                        for n, c in accent_colours(self.orig_blobs[k], centre, min_alpha):
                            count[c] = count.get(c, 0) + n
                    except Exception:
                        pass
                total = sum(count.values())
                if total:
                    main = [c for c, n in count.items() if n * 20 >= total] or [max(count, key=count.get)]
                    ref = max(main, key=lambda c: (max(c), count[c]))
                    break
        cache[skin] = ref
        return ref

    def custom_recipe(self, skin, rgb):
        centre, cands = self.skin_accent(skin)
        ref = self.skin_reference(skin)
        if centre is None or ref is None:
            return None
        return custom_recipe(centre, ref, rgb)

    def recolour_some(self, skin, indices, hue, p, shift=None):
        centre, cands = self.skin_accent(skin)
        out = {}
        if centre is None:
            return out
        for k in indices:
            nb = recolour_blob(self.orig_blobs[k], centre, hue, p, shift)
            if nb and nb != self.orig_blobs[k]:
                out[k] = nb
        return out

    def apply_colour(self, skin, hue, p, shift=None, source='colour preset'):
        centre, cands = self.skin_accent(skin)
        new = self.recolour_some(skin, cands, hue, p, shift)
        self.replacements.clear()
        self.loose_override = {}
        for k, nb in new.items():
            self.replacements[k] = (nb, source, 'ok')
            for lp in self.loose_twins(k):
                lb = self._loose_blob[lp]
                if lb != self.orig_blobs[k] and self._loose_info[lp][1] == image_dims(self.orig_blobs[k]):
                    self.loose_override[lp] = (source, recolour_blob(lb, centre, hue, p, shift) or lb)
        if self.__dict__.get('mirror_loose') is not None and hasattr(self, '_loose_blob'):
            self._final()
        return len(self.replacements)

    def apply_custom(self, skin, rgb):
        recipe = self.custom_recipe(skin, rgb)
        if recipe is None:
            self.replacements.clear()
            return 0
        return self.apply_colour(skin, *recipe, source='custom colour ' + hex_of(rgb))

    def apply_stock(self, skin):
        self.replacements.clear()
        self.loose_override = {}
        for k, n in enumerate(self.names):
            m = SKIN_RE.search(n)
            if not m or m.group(1) != skin:
                continue
            src = os.path.join(STOCK_DIR, *n.split('\\'))
            if not os.path.isfile(src):
                continue
            with open(src, 'rb') as f:
                blob = f.read()
            dims = image_dims(blob)
            if dims != image_dims(self.orig_blobs[k]):
                continue
            changed = blob != self.orig_blobs[k]
            for lp in self.loose_twins(k):
                lsrc = os.path.join(STOCK_DIR, '_loose', *lp.strip('/').split('/'))
                want = blob
                if os.path.isfile(lsrc):
                    with open(lsrc, 'rb') as f:
                        want = f.read()
                    if image_dims(want) != dims:
                        continue
                    self.loose_override[lp] = ('stock', want)
                if self._loose_info[lp][1] == dims and self._loose_blob[lp] != want:
                    changed = True
            if changed:
                self.replacements[k] = (blob, 'stock', 'ok')
        squeezed = self.__dict__.get('_squeezed')
        if squeezed is None:
            squeezed = self._squeezed = {}
            for k, b in enumerate(self.orig_blobs):
                if b'iTXt' in b[:4096]:
                    nb = png_unsqueeze_text(b)
                    if nb is not None:
                        squeezed[k] = nb
        for k, nb in squeezed.items():
            self.replacements.setdefault(k, (nb, 'stock', 'ok'))
        return len(self.replacements)

    def background_index(self, skin):
        want = 'img_hmc_bg_%s.png' % skin.lower()
        hits = [k for k, n in enumerate(self.names) if n.split('\\')[-1].lower() == want]
        hits.sort(key=lambda k: 'background' not in self.names[k].lower())
        return hits[0] if hits else None

    def apply_background(self, skin, src_path, brightness=1.0):
        k = self.background_index(skin)
        if k is None:
            return False
        dims = image_dims(self.orig_blobs[k])
        if not dims:
            raise ToolError('The background image %s could not be read.' % self.names[k])
        orig = self.orig_blobs[k]
        fits = None
        for blob in background_blobs(src_path, tuple(dims), brightness):
            if blob == orig:
                self.replacements.pop(k, None)
                return False
            if self._fit(orig, blob, True)[0] is not None:
                fits = blob
                break
        if fits is None:
            self.replacements.pop(k, None)
            raise ToolError('This picture cannot be used as the home screen background.\n\nThe background in this '
                            'file is a %s-byte image and the file has no free space, so a new one has to pack into '
                            'those same %s bytes. A plain colour does; a photo does not. This tool never moves '
                            'other images to make room.' % (format(len(orig), ','), format(len(orig), ',')))
        self.replacements[k] = (fits, src_path, 'ok')
        return True

    def loose_twins(self, k):
        base = self.names[k].split('\\')[-1].lower()
        return self.loose.get(base, [])

    def extract(self, outdir, indices):
        for k in indices:
            dst = os.path.join(outdir, *self.names[k].split('\\'))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'wb') as f:
                f.write(self.orig_blobs[k])
        return len(indices)

    def set_replacement(self, k, src_path, resize=True):
        blob, note = prepare_replacement(src_path, self.orig_blobs[k], self.names[k], resize)
        if blob is None:
            self.replacements.pop(k, None)
            return False, note
        self.replacements[k] = (blob, src_path, note)
        return True, note

    def import_folder(self, folder_path, indices, resize=True):
        flat, rel = {}, {}
        for root, _, fns in os.walk(folder_path):
            for fn in fns:
                full = os.path.join(root, fn)
                flat.setdefault(fn.lower(), []).append(full)
                rel[os.path.relpath(full, folder_path).replace('/', '\\').lower()] = full
        base_count = {}
        for i in indices:
            b = self.names[i].split('\\')[-1].lower()
            base_count[b] = base_count.get(b, 0) + 1
        changed, problems = [], []
        for k in indices:
            parts = self.names[k].split('\\')
            cand = None
            for depth in range(len(parts)):
                cand = rel.get('\\'.join(parts[depth:]).lower())
                if cand:
                    break
            if cand is None:
                hits = flat.get(parts[-1].lower(), [])
                if len(hits) == 1 and base_count[parts[-1].lower()] == 1:
                    cand = hits[0]
            if cand is None:
                continue
            try:
                did, note = self.set_replacement(k, cand, resize)
                if did:
                    changed.append((k, note))
            except ToolError as ex:
                problems.append('%s: %s' % (self.names[k], ex))
        return changed, problems

    def default_output(self):
        stem, ext = os.path.splitext(self.path)
        return stem + '_patched' + (ext or '.vbf')

    def _loose_targets(self):
        out = []
        if self.mirror_loose:
            for k in sorted(self.replacements):
                blob, src = self.replacements[k][:2]
                for lp in self.loose_twins(k):
                    b = blob
                    ov = self.loose_override.get(lp)
                    if ov and ov[0] == src and image_dims(ov[1]) == image_dims(blob):
                        b = ov[1]
                    out.append((k, lp, self._loose_info[lp][1] == image_dims(b), b))
        return out

    def _fit(self, orig, blob, soften):
        mem = self.__dict__.setdefault('_fit_cache', {})
        key = hashlib.sha1(FIT_VERSION + bytes([bool(soften), zopfli_zlib is not None]) + struct.pack('<I', len(orig))
                           + orig + blob).hexdigest()
        if key in mem:
            return mem[key]
        path = os.path.join(DATA_DIR, 'cache', 'fit', key[:2], key)
        res = None
        try:
            with open(path, 'rb') as f:
                raw = f.read()
            ok, nudge, over = struct.unpack_from('<BBi', raw, 0)
            data = raw[6:]
            if ok == 1 and len(data) == len(orig):
                res = (data, nudge, 0)
            elif ok == 0 and not data:
                res = (None, 0, None if over == -2 ** 31 else over)
        except (OSError, struct.error):
            pass
        if res is None:
            data, nudge, over = res = png_fit(blob, orig, soften)
            if len(orig) <= 262144:
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path + '.tmp', 'wb') as f:
                        f.write(struct.pack('<BBi', 1 if data is not None else 0, nudge,
                                            -2 ** 31 if over is None else over) + (data or b''))
                    os.replace(path + '.tmp', path)
                except OSError:
                    pass
        mem[key] = res
        return res

    def _final(self):
        jobs = []
        for k in sorted(self.replacements):
            blob, src = self.replacements[k][:2]
            jobs.append((k, None, self.orig_blobs[k], blob, src))
        targets = self._loose_targets()
        for k, lp, upd, b in targets:
            if upd:
                jobs.append((k, lp, self._loose_blob[lp], b, self.replacements[k][1]))

        def run(job):
            k, lp, orig, blob, src = job
            if src == 'stock' or blob == orig:
                return blob, 0, 0
            return self._fit(orig, blob, True)
        todo = [j for j in jobs if j[4] != 'stock']
        if len(todo) > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(12, os.cpu_count() or 2)) as ex:
                results = list(ex.map(run, jobs))
        else:
            results = [run(j) for j in jobs]
        blobs, fitted, problems, nudged = {}, {}, [], {}
        for (k, lp, orig, blob, src), (data, nudge, over) in zip(jobs, results):
            name = lp or self.names[k]
            if data is None:
                problems.append((name, over))
                continue
            if nudge:
                nudged[name] = nudge
            if lp is None:
                blobs[k] = data
            else:
                fitted[lp] = data
        loose = [(k, lp, upd, fitted.get(lp, b) if upd else b) for k, lp, upd, b in targets if not upd or lp in fitted]
        return blobs, loose, problems, nudged

    def _in_place(self, blobs, loose):
        return (all(len(b) == len(self.orig_blobs[k]) for k, b in blobs.items())
                and all(len(b) == len(self._loose_blob[lp]) for k, lp, upd, b in loose if upd))

    def space_text(self):
        blobs, loose, problems, nudged = self._final()
        if problems:
            name, over = problems[0]
            return 'over', ('%d image(s) cannot be stored in their original place (%s%s%s) - cannot patch%s'
                            % (len(problems), name.replace('\\', '/').split('/')[-1],
                               ' is %s bytes too large' % format(over, ',') if over and over > 0 else '',
                               ', ...' if len(problems) > 1 else '',
                               '' if zopfli_zlib is not None else '. Install zopfli (pip install zopfli) and try again'))
        if not blobs:
            return 'ok', 'Nothing to change'
        if self._in_place(blobs, loose):
            return 'ok', 'All %d replacement(s) fit exactly in their original place; nothing else in the file moves' % len(blobs)
        return 'ok', 'The stock images will be put back and the archive laid out in its original order'

    def build_image(self):
        blobs, loose, problems, nudged = self._final()
        if problems:
            lines = ['%s%s' % (n, ' (%s bytes too large)' % format(o, ',') if o and o > 0 else '') for n, o in problems[:8]]
            raise ToolError('%d image(s) cannot be stored in their original place, and this tool never moves anything '
                            'else to make room:\n  %s%s%s' % (
                                len(problems), '\n  '.join(lines), '\n  ...' if len(problems) > 8 else '',
                                '' if zopfli_zlib is not None else '\nInstalling zopfli (pip install zopfli) lets '
                                'more images fit.'))
        fat = Fat32(bytearray(self.orig_img))
        files = {e.path: e for e in fat.walk() if not e.isdir}
        ae = files[self.arc_path]
        arc = Iarc(fat.read_file(ae))
        report = []
        expected_loose = {}
        loose_jobs = []
        for k, lp, upd, lb in loose:
            if upd:
                loose_jobs.append((files[lp], lb))
                expected_loose[lp] = lb
            else:
                report.append('%s: loose file %s has different dimensions; left unchanged' % (self.names[k], lp))

        if self._in_place(blobs, loose):
            head = bytes(arc.buf[:arc.off_d])
            for k, b in sorted(blobs.items()):
                arc.put(k, b)
                note = nudged.get(self.names[k])
                report.append('%s: %d bytes, replaced in place%s' % (
                    self.names[k], len(b),
                    '; some new colour values moved by up to %d of 255 to fit' % note if note else ''))
            for le, lb in loose_jobs:
                report.append('%s: %d bytes, loose copy replaced in place' % (le.path, len(lb)))
            if bytes(arc.buf[:arc.off_d]) != head or len(arc.buf) != ae.size:
                raise ToolError('Internal error: the archive index changed.')
            touched = []
            for e, data in [(ae, bytes(arc.buf))] + loose_jobs:
                chain = fat.chain(e.cluster)
                fat.write_file(e, data)
                if fat.chain(e.cluster) != chain:
                    raise ToolError('Internal error: the cluster chain of %s changed.' % e.path)
                touched += [(fat.coff(c), fat.coff(c) + fat.csz) for c in chain]
            self._prove_in_place(fat.d, touched)
            report.append('file table, directories, archive index and every other file are byte-identical to the input')
        elif all(v[1] == 'stock' for v in self.replacements.values()):
            def clusters(nbytes):
                return max(1, -(-nbytes // fat.csz))
            loose_net = sum(clusters(len(b)) - len(fat.chain(le.cluster)) for le, b in loose_jobs)
            max_size = (len(fat.chain(ae.cluster)) + len(fat.free_clusters()) - loose_net) * fat.csz
            arc.rebuild(blobs, min_len=min(ae.size, max_size), order=range(arc.count))
            if len(arc.buf) > max_size:
                raise ToolError('The stock images do not fit back into this file (%s bytes short).'
                                % format(len(arc.buf) - max_size, ','))
            for k in sorted(blobs):
                report.append('%s: %d -> %d bytes, restored to stock' % (self.names[k], len(self.orig_blobs[k]), len(blobs[k])))
            report.append('archive laid out in its original order')
            if len(arc.buf) != ae.size:
                report.append('archive size changed by %+d bytes' % (len(arc.buf) - ae.size))
            jobs = [(ae, bytes(arc.buf))] + loose_jobs
            jobs.sort(key=lambda j: clusters(len(j[1])) - len(fat.chain(j[0].cluster)))
            for e, data in jobs:
                fat.write_file(e, data)
        else:
            raise ToolError('Internal error: a replacement is not the same length as the original.')
        if len(fat.d) != len(self.orig_img):
            raise ToolError('Internal error: image size changed.')
        return bytes(fat.d), report, blobs, expected_loose

    def _prove_in_place(self, new, touched):
        a, b = memoryview(new), memoryview(self.orig_img)
        pos = 0
        for lo, hi in sorted(touched):
            if lo > pos and a[pos:lo] != b[pos:lo]:
                raise ToolError('Internal error: something outside the replaced images changed (near byte %d).' % pos)
            pos = max(pos, hi)
        if a[pos:] != b[pos:]:
            raise ToolError('Internal error: something outside the replaced images changed (near byte %d).' % pos)

    def patch(self, out_path=None, verify=True):
        log = self.log
        if not self.replacements:
            raise ToolError('No images have been replaced yet.')
        out_path = out_path or self.default_output()
        if os.path.abspath(out_path).lower() == self.path.lower():
            raise ToolError('Refusing to overwrite the input file.')
        log('Building patched image (%d replacement(s))...' % len(self.replacements))
        new_img, report, expected_arc, expected_loose = self.build_image()
        for line in report:
            log('  ' + line)
        blocks = list(self.block_data)
        blocks[self.img_block] = new_img
        body = bytearray()
        tmpdir = os.path.join(self.workdir, 'pack')
        os.makedirs(tmpdir, exist_ok=True)
        try:
            for n, d in enumerate(blocks):
                addr = self.vbf.blocks[n][0]
                if d == self.block_data[n]:
                    comp = self.vbf.blocks[n][1]
                elif self.vbf.data_format == 0x10:
                    stock = os.path.join(tmpdir, 'stock.bin')
                    src, dst = os.path.join(tmpdir, 'in.bin'), os.path.join(tmpdir, 'out.bin')
                    with open(stock, 'wb') as f:
                        f.write(self.vbf.blocks[n][1])
                    with open(src, 'wb') as f:
                        f.write(d)
                    log('Re-encoding block %d around the changes...' % n)
                    info = run_helper('s', stock, src, dst)
                    with open(dst, 'rb') as f:
                        comp = f.read()
                    log('  %s; compressed size %d -> %d bytes' % (info, len(self.vbf.blocks[n][1]), len(comp)))
                else:
                    comp = d
                body += struct.pack('>II', addr, len(comp)) + comp + struct.pack('>H', crc16(d))
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        new_f = b'0x%08X' % crc32(bytes(body))
        header, cnt = re.subn(rb'(file_checksum\s*=\s*)0x[0-9A-Fa-f]{8}', lambda m: m.group(1) + new_f, self.vbf.header)
        if cnt != 1:
            raise ToolError('Could not update file_checksum in the VBF header.')
        tmp_out = out_path + '.tmp'
        with open(tmp_out, 'wb') as f:
            f.write(header)
            f.write(body)
        try:
            if verify:
                log('Verifying the new file by unpacking it again...')
                self._verify(tmp_out, new_img, blocks, expected_arc, expected_loose)
            os.replace(tmp_out, out_path)
        except Exception:
            if os.path.exists(tmp_out):
                os.remove(tmp_out)
            raise
        log('Wrote %s (%.1f MB)%s' % (out_path, os.path.getsize(out_path) / 1e6, ' - verified' if verify else ''))
        return out_path

    def _verify(self, vbf_path, new_img, blocks, expected_arc, expected_loose):
        v = Vbf(vbf_path)
        if v.body_crc_ok is not True:
            raise ToolError('Verification failed: file checksum mismatch.')
        if len(v.blocks) != len(blocks):
            raise ToolError('Verification failed: block count changed.')
        vdir = os.path.join(self.workdir, 'verify')
        shutil.rmtree(vdir, ignore_errors=True)
        try:
            paths = v.unpack(vdir, lambda s: None)
            for n, p in enumerate(paths):
                with open(p, 'rb') as f:
                    if f.read() != blocks[n]:
                        raise ToolError('Verification failed: block %d does not unpack to the expected data.' % n)
        finally:
            shutil.rmtree(vdir, ignore_errors=True)
        fat = Fat32(bytearray(new_img))
        files = {e.path: e for e in fat.walk() if not e.isdir}
        ofat = Fat32(bytearray(self.orig_img))
        ofiles = {e.path: e for e in ofat.walk() if not e.isdir}
        if set(files) != set(ofiles):
            raise ToolError('Verification failed: the file list in the image changed.')
        for p, e in files.items():
            if p == self.arc_path:
                continue
            data = fat.read_file(e)
            want = expected_loose.get(p)
            if want is None:
                want = ofat.read_file(ofiles[p])
            if data != want:
                raise ToolError('Verification failed: %s has unexpected content.' % p)
        arc = Iarc(fat.read_file(files[self.arc_path]))
        if arc.names != self.names:
            raise ToolError('Verification failed: archive names changed.')
        for k in range(arc.count):
            want = expected_arc.get(k, self.orig_blobs[k])
            got = arc.get(k)
            if got != want:
                raise ToolError('Verification failed: archive entry %s has unexpected content.' % self.names[k])
            if k in self.replacements and Image is not None:
                Image.open(io.BytesIO(got)).load()


def run_gui(initial=None):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from PIL import ImageTk

    class App:
        def __init__(self, root):
            self.root = root
            root.title('SPA Theme Tool')
            root.geometry('1100x900')
            root.minsize(900, 800)
            self.sess = None
            self.q = queue.Queue()
            self.busy = False
            self.visible = []
            self._photos = {}

            top = ttk.Frame(root, padding=(8, 8, 8, 4))
            top.pack(fill='x')
            self.btn_open = ttk.Button(top, text='Open VBF...', command=self.open_vbf)
            self.btn_open.pack(side='left')
            self.lbl_file = ttk.Label(top, text='No file loaded', foreground='#555')
            self.lbl_file.pack(side='left', padx=10)
            self.var_adv = tk.BooleanVar(value=False)
            ttk.Checkbutton(top, text='Advanced mode', variable=self.var_adv, command=self.show_mode).pack(side='right')

            self.build_simple(root)
            adv = self.adv = ttk.Frame(root)
            filt = ttk.Frame(adv, padding=(8, 0, 8, 4))
            filt.pack(fill='x')
            ttk.Label(filt, text='Folder:').pack(side='left')
            self.var_folder = tk.StringVar(value='HomeScreen')
            self.cmb_folder = ttk.Combobox(filt, textvariable=self.var_folder, state='readonly', width=22)
            self.cmb_folder.pack(side='left', padx=(4, 12))
            self.cmb_folder.bind('<<ComboboxSelected>>', lambda e: self.refresh())
            ttk.Label(filt, text='Skin:').pack(side='left')
            self.skin_labels = ['All skins'] + ['%s (%s)' % (n, s) for s, n in SKINS] + ['No skin suffix']
            self.skin_keys = [None] + [s for s, n in SKINS] + ['none']
            self.var_skin = tk.StringVar(value=self.skin_labels[0])
            self.cmb_skin = ttk.Combobox(filt, textvariable=self.var_skin, values=self.skin_labels, state='readonly', width=22)
            self.cmb_skin.pack(side='left', padx=(4, 12))
            self.cmb_skin.bind('<<ComboboxSelected>>', lambda e: self.refresh())
            ttk.Label(filt, text='Preview background:').pack(side='left')
            self.var_bg = tk.StringVar(value='Dark')
            cb = ttk.Combobox(filt, textvariable=self.var_bg, values=['Dark', 'Black', 'Light', 'Magenta'], state='readonly', width=9)
            cb.pack(side='left', padx=4)
            cb.bind('<<ComboboxSelected>>', lambda e: self.show_preview())
            self.lbl_count = ttk.Label(filt, text='')
            self.lbl_count.pack(side='right')

            mid = ttk.Panedwindow(adv, orient='horizontal')
            left = ttk.Frame(mid)
            cols = ('dims', 'bytes', 'status')
            self.tree = ttk.Treeview(left, columns=cols, selectmode='extended')
            self.tree.heading('#0', text='Image')
            self.tree.heading('dims', text='Size')
            self.tree.heading('bytes', text='Bytes')
            self.tree.heading('status', text='Status')
            self.tree.column('#0', width=360)
            self.tree.column('dims', width=80, anchor='e')
            self.tree.column('bytes', width=70, anchor='e')
            self.tree.column('status', width=170)
            sb = ttk.Scrollbar(left, orient='vertical', command=self.tree.yview)
            self.tree.configure(yscrollcommand=sb.set)
            self.tree.pack(side='left', fill='both', expand=True)
            sb.pack(side='left', fill='y')
            self.tree.tag_configure('replaced', foreground='#0a58ca')
            self.tree.bind('<<TreeviewSelect>>', lambda e: self.show_preview())
            self.tree.bind('<Double-1>', lambda e: self.replace_selected())
            mid.add(left, weight=3)

            right = ttk.Frame(mid)
            self.lbl_info = ttk.Label(right, text='', wraplength=420, justify='left')
            self.lbl_info.pack(side='bottom', anchor='w', pady=4)
            ttk.Label(right, text='Original').pack(anchor='w')
            self.cv_orig = tk.Canvas(right, height=230, highlightthickness=1, highlightbackground='#888')
            self.cv_orig.pack(fill='both', expand=True)
            ttk.Label(right, text='Replacement').pack(anchor='w', pady=(6, 0))
            self.cv_new = tk.Canvas(right, height=230, highlightthickness=1, highlightbackground='#888')
            self.cv_new.pack(fill='both', expand=True)
            for cv in (self.cv_orig, self.cv_new):
                cv.bind('<Configure>', lambda e: self.show_preview())
            mid.add(right, weight=2)

            btns = ttk.Frame(adv, padding=(8, 2, 8, 2))
            self.btn_extract = ttk.Button(btns, text='Extract shown images...', command=self.extract)
            self.btn_replace = ttk.Button(btns, text='Replace selected...', command=self.replace_selected)
            self.btn_import = ttk.Button(btns, text='Import edited folder...', command=self.import_folder)
            self.btn_revert = ttk.Button(btns, text='Revert selected', command=self.revert_selected)
            self.btn_revert_all = ttk.Button(btns, text='Revert all', command=self.revert_all)
            for b in (self.btn_extract, self.btn_replace, self.btn_import, self.btn_revert, self.btn_revert_all):
                b.pack(side='left', padx=(0, 6))
            self.btn_patch = ttk.Button(btns, text='Patch VBF', command=self.patch)
            self.btn_patch.pack(side='right')

            opts = ttk.Frame(adv, padding=(8, 0, 8, 2))
            self.var_resize = tk.BooleanVar(value=True)
            self.var_mirror = tk.BooleanVar(value=True)
            ttk.Checkbutton(opts, text='Resize replacements to the original dimensions', variable=self.var_resize).pack(side='left')
            ttk.Checkbutton(opts, text='Also update same-named loose files in /APL/RES/Skins', variable=self.var_mirror,
                            command=self.update_counts).pack(side='left', padx=14)
            self.lbl_repl = ttk.Label(opts, text='')
            self.lbl_repl.pack(side='right')

            sp = ttk.Frame(adv, padding=(8, 0, 8, 2))
            self.lbl_space = tk.Label(sp, text='', anchor='w', font=('Segoe UI', 9, 'bold'))
            self.lbl_space.pack(side='left')

            bot = ttk.Frame(root, padding=(8, 2, 8, 8))
            self.pb = ttk.Progressbar(bot, mode='indeterminate')
            self.pb.pack(fill='x')
            self.txt = tk.Text(bot, height=6, state='disabled', wrap='word', font=('Consolas', 9))
            self.txt.pack(fill='x', pady=(4, 0))
            bot.pack(side='bottom', fill='x')
            for fr in (sp, opts, btns):
                fr.pack(side='bottom', fill='x')
            mid.pack(fill='both', expand=True, padx=8, pady=4)

            self.load_themes()
            self.show_mode()
            self.set_busy(False)
            root.after(80, self.poll)
            if initial:
                root.after(200, lambda: self.load(initial))

        def build_simple(self, root):
            simple = self.simple = ttk.Frame(root, padding=(8, 0, 8, 4))
            sl = ttk.Frame(simple)
            sl.pack(side='left', fill='y')
            ttk.Label(sl, text='1. Theme to change', font=('Segoe UI', 10, 'bold')).pack(anchor='w')
            self.var_sskin = tk.StringVar(value='Performance')
            self.cmb_sskin = ttk.Combobox(sl, textvariable=self.var_sskin, state='readonly', width=30,
                                          values=[n for c, n in SKINS])
            self.cmb_sskin.pack(anchor='w', pady=(2, 8))
            self.cmb_sskin.bind('<<ComboboxSelected>>', lambda e: self.simple_apply())
            ttk.Label(sl, text='2. New colour', font=('Segoe UI', 10, 'bold')).pack(anchor='w', pady=(0, 2))
            bgf = ttk.Frame(sl)
            bgf.pack(side='bottom', fill='x', pady=(8, 0))
            ttk.Label(bgf, text='3. Home screen background (optional)', font=('Segoe UI', 10, 'bold')).pack(anchor='w')
            self.bg_path = None
            self.lbl_bg = ttk.Label(bgf, text='Stock background', foreground='#555', wraplength=250, justify='left')
            self.lbl_bg.pack(anchor='w', pady=(2, 4))
            row = ttk.Frame(bgf)
            row.pack(fill='x')
            self.btn_bg = ttk.Button(row, text='Choose image...', command=self.choose_background)
            self.btn_bg.pack(side='left')
            self.btn_bg_clear = ttk.Button(row, text='Remove', command=lambda: self.set_background(None))
            self.btn_bg_clear.pack(side='left', padx=(6, 0))
            row = ttk.Frame(bgf)
            row.pack(fill='x', pady=(4, 0))
            ttk.Label(row, text='Brightness:').pack(side='left')
            self.var_bright = tk.StringVar(value=BRIGHTNESS[0][0])
            self.cmb_bright = ttk.Combobox(row, textvariable=self.var_bright, state='readonly', width=6,
                                           values=[n for n, f in BRIGHTNESS])
            self.cmb_bright.pack(side='left', padx=(4, 0))
            self.cmb_bright.bind('<<ComboboxSelected>>', lambda e: self.simple_apply())
            self.colour_source = 'theme'
            self.build_picker(sl)
            ttk.Label(sl, text='Or pick a ready-made colour:').pack(anchor='w', pady=(8, 2))
            box = ttk.Frame(sl)
            box.pack(fill='both', expand=True)
            self.theme_tree = ttk.Treeview(box, show='tree', selectmode='browse', height=4)
            self.theme_tree.column('#0', width=230)
            tsb = ttk.Scrollbar(box, orient='vertical', command=self.theme_tree.yview)
            self.theme_tree.configure(yscrollcommand=tsb.set)
            self.theme_tree.pack(side='left', fill='both', expand=True)
            tsb.pack(side='left', fill='y')
            self.theme_tree.bind('<<TreeviewSelect>>', lambda e: self.theme_picked())

            sr = ttk.Frame(simple)
            sr.pack(side='left', fill='both', expand=True, padx=(14, 0))
            foot = ttk.Frame(sr)
            foot.pack(side='bottom', fill='x', pady=(8, 0))
            self.btn_patch_simple = ttk.Button(foot, text='4. Patch VBF', command=lambda: self.patch(simple=True))
            self.btn_patch_simple.pack(side='right', ipadx=18, ipady=6)
            self.lbl_simple = tk.Label(foot, text='', anchor='w', justify='left', wraplength=560, font=('Segoe UI', 9))
            self.lbl_simple.pack(side='left', fill='x')
            self.lbl_now = ttk.Label(sr, text='Now', font=('Segoe UI', 10, 'bold'))
            self.lbl_now.pack(anchor='w')
            self.cv_now = tk.Canvas(sr, height=180, background='#141414', highlightthickness=1, highlightbackground='#888')
            self.cv_now.pack(fill='both', expand=True)
            self.lbl_after = ttk.Label(sr, text='After patching', font=('Segoe UI', 10, 'bold'))
            self.lbl_after.pack(anchor='w', pady=(8, 0))
            self.cv_after = tk.Canvas(sr, height=180, background='#141414', highlightthickness=1, highlightbackground='#888')
            self.cv_after.pack(fill='both', expand=True)
            for cv in (self.cv_now, self.cv_after):
                cv.bind('<Configure>', lambda e: self.simple_preview())
            self.colours = {}
            self.name_idx = {}
            self._applied = None
            self._tried = None
            self._settle = 0.0
            self._live = None
            self._live_job = None

        PICK_W, PICK_H, HUE_H = 256, 130, 18

        def build_picker(self, parent):
            W, H, HH = self.PICK_W, self.PICK_H, self.HUE_H
            cust = ttk.Frame(parent)
            cust.pack(anchor='w', pady=(2, 0))
            self.hsv = [218 / 360.0, 0.76, 1.0]
            self.custom_rgb = (61, 125, 255)
            self._sv_hue = None
            ramp = Image.linear_gradient('L')
            self._ramp_x = ramp.transpose(Image.ROTATE_90)
            self._ramp_y = ramp.transpose(Image.FLIP_TOP_BOTTOM)
            full = Image.new('L', (256, 256), 255)
            self._hue_photo = ImageTk.PhotoImage(
                Image.merge('HSV', (self._ramp_x, full, full)).convert('RGB').resize((W, HH), Image.BILINEAR))

            self.cv_sv = tk.Canvas(cust, width=W, height=H, highlightthickness=0, bd=0, cursor='crosshair')
            self.cv_sv.pack(anchor='w')
            self.cv_hue = tk.Canvas(cust, width=W, height=HH, highlightthickness=0, bd=0, cursor='sb_h_double_arrow')
            self.cv_hue.pack(anchor='w', pady=(6, 8))
            self.cv_hue.create_image(0, 0, anchor='nw', image=self._hue_photo)
            for ev in ('<Button-1>', '<B1-Motion>'):
                self.cv_sv.bind(ev, self.sv_drag)
                self.cv_hue.bind(ev, self.hue_drag)

            row = ttk.Frame(cust)
            row.pack(anchor='w', fill='x')
            self.cv_swatch = tk.Canvas(row, width=44, height=24, highlightthickness=1, highlightbackground='#888')
            self.cv_swatch.pack(side='left')
            ttk.Label(row, text='Hex').pack(side='left', padx=(10, 4))
            self.var_hex = tk.StringVar()
            self.ent_hex = tk.Entry(row, textvariable=self.var_hex, width=9, font=('Consolas', 10))
            self.ent_hex.pack(side='left')
            self.ent_hex.bind('<KeyRelease>', lambda e: self.hex_typed(False))
            self.ent_hex.bind('<<Paste>>', lambda e: self.root.after_idle(lambda: self.hex_typed(False)))
            self.ent_hex.bind('<Return>', lambda e: self.hex_typed(True))
            self.ent_hex.bind('<FocusOut>', lambda e: self.hex_typed(True))

            row = ttk.Frame(cust)
            row.pack(anchor='w', pady=(8, 0))
            self.var_rgb = []
            for n, lab in enumerate('RGB'):
                ttk.Label(row, text=lab).pack(side='left', padx=(0 if n == 0 else 8, 3))
                var = tk.StringVar()
                sp = ttk.Spinbox(row, from_=0, to=255, width=4, textvariable=var, command=self.rgb_typed)
                sp.pack(side='left')
                sp.bind('<KeyRelease>', lambda e: self.rgb_typed())
                sp.bind('<FocusOut>', lambda e: self.picker_show())
                self.var_rgb.append(var)

            self.btn_ref = ttk.Button(cust, text="Start from the theme's own colour", command=self.picker_from_theme)
            self.btn_ref.pack(anchor='w', pady=(8, 0))
            self.picker_show()

        def picker_show(self, source=None):
            W, H, HH = self.PICK_W, self.PICK_H, self.HUE_H
            h, s, v = self.hsv
            hue8 = int(round(h * 256)) % 256
            if hue8 != self._sv_hue:
                self._sv_hue = hue8
                im = Image.merge('HSV', (Image.new('L', (256, 256), hue8), self._ramp_x, self._ramp_y))
                self._sv_photo = ImageTk.PhotoImage(im.convert('RGB').resize((W, H), Image.BILINEAR))
                self.cv_sv.delete('all')
                self.cv_sv.create_image(0, 0, anchor='nw', image=self._sv_photo)
            self.cv_sv.delete('mark')
            x, y = s * (W - 1), (1 - v) * (H - 1)
            self.cv_sv.create_oval(x - 7, y - 7, x + 7, y + 7, outline='#000000', width=1, tags='mark')
            self.cv_sv.create_oval(x - 6, y - 6, x + 6, y + 6, outline='#ffffff', width=2, tags='mark')
            self.cv_hue.delete('mark')
            x = h * (W - 1)
            self.cv_hue.create_rectangle(x - 4, 0, x + 4, HH - 1, outline='#000000', width=1, tags='mark')
            self.cv_hue.create_rectangle(x - 3, 1, x + 3, HH - 2, outline='#ffffff', width=2, tags='mark')
            self.cv_swatch.configure(background=hex_of(self.custom_rgb))
            if source != 'hex':
                self.var_hex.set(hex_of(self.custom_rgb))
                self.ent_hex.configure(foreground='#000000')
            if source != 'rgb':
                for var, c in zip(self.var_rgb, self.custom_rgb):
                    var.set(str(c))

        def picker_set_hsv(self, h, s, v, source=None):
            self.hsv = [min(1.0, max(0.0, h)), min(1.0, max(0.0, s)), min(1.0, max(0.0, v))]
            rgb = tuple(int(round(c * 255)) for c in colorsys.hsv_to_rgb(self.hsv[0] % 1.0, self.hsv[1], self.hsv[2]))
            self.picker_commit(rgb, source)

        def picker_set_rgb(self, rgb, source=None):
            h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in rgb))
            if v == 0:
                h, s = self.hsv[0], self.hsv[1]
            elif s == 0:
                h = self.hsv[0]
            elif h == 0 and self.hsv[0] == 1.0:
                h = 1.0
            self.hsv = [h, s, v]
            self.picker_commit(tuple(rgb), source)

        def picker_commit(self, rgb, source):
            changed = rgb != self.custom_rgb
            self.custom_rgb = rgb
            self.picker_show(source)
            if changed:
                self.use_custom()
                self.custom_changed()

        def sv_drag(self, e):
            self.cv_sv.focus_set()
            self.use_custom()
            self.picker_set_hsv(self.hsv[0], e.x / (self.PICK_W - 1.0), 1 - e.y / (self.PICK_H - 1.0))

        def hue_drag(self, e):
            self.cv_hue.focus_set()
            self.use_custom()
            self.picker_set_hsv(e.x / (self.PICK_W - 1.0), self.hsv[1], self.hsv[2])

        def hex_typed(self, final):
            rgb = parse_hex(self.var_hex.get(), short=final)
            if rgb is None:
                if final:
                    self.picker_show()
                else:
                    self.ent_hex.configure(foreground='#c00000')
                return
            self.ent_hex.configure(foreground='#000000')
            self.picker_set_rgb(rgb, None if final else 'hex')

        def rgb_typed(self):
            try:
                rgb = tuple(int(var.get()) for var in self.var_rgb)
            except ValueError:
                return
            if all(0 <= c <= 255 for c in rgb):
                self.picker_set_rgb(rgb, 'rgb')

        def picker_from_theme(self):
            if not self.sess:
                messagebox.showinfo('Custom colour', 'Open a VBF file first.')
                return
            ref = self.sess.skin_reference(self.simple_skin())
            if ref is None:
                messagebox.showinfo('Custom colour', 'The %s theme has no accent colour in this file.' % self.var_sskin.get())
                return
            self.use_custom()
            self.picker_set_rgb(ref)

        def custom_active(self):
            return self.colour_source == 'custom'

        def use_custom(self):
            if self.colour_source == 'custom':
                return
            self.colour_source = 'custom'
            self._live = None
            self.theme_tree.selection_remove(*self.theme_tree.selection())
            self.custom_changed()

        def theme_picked(self):
            if not self.theme_tree.selection():
                return
            self.colour_source = 'theme'
            self._live = None
            self.simple_apply()

        def custom_changed(self):
            if not self.custom_active():
                return
            self._settle = time.monotonic() + 0.25
            self.simple_status()
            if self._live_job is None:
                self._live_job = self.root.after(15, self.live_update)

        def live_update(self):
            self._live_job = None
            s = self.sess
            if not s or self.var_adv.get() or not self.custom_active():
                return
            skin = self.simple_skin()
            if skin not in s.__dict__.get('_accent', {}):
                return
            key = self.simple_key()
            if self._live and self._live[0] == key:
                return
            recipe = s.custom_recipe(skin, self.custom_rgb)
            self._live = (key, s.recolour_some(skin, self.preview_indices(), *recipe) if recipe else {})
            self.simple_preview(only_after=True)

        def sync_simple(self):
            if not self.sess or self.busy or self.var_adv.get() or time.monotonic() < self._settle:
                return
            key = self.simple_key()
            if key != self._applied and key != self._tried:
                self.simple_apply()

        def choice_label(self, choice):
            if choice is None:
                return 'no change'
            if choice == '__stock__':
                return 'Stock'
            if isinstance(choice, tuple):
                return 'custom colour ' + hex_of(choice[1])
            return choice

        def show_mode(self):
            if self.var_adv.get():
                self.simple.pack_forget()
                self.adv.pack(fill='both', expand=True)
                self.refresh()
            else:
                self.adv.pack_forget()
                self.simple.pack(fill='both', expand=True)
                self.simple_status()
                self.simple_preview()

        def load_themes(self):
            self._swatches = []

            def add(iid, label, rgb):
                ph = ImageTk.PhotoImage(Image.new('RGB', (26, 14), rgb))
                self._swatches.append(ph)
                self.theme_tree.insert('', 'end', iid=iid, text='  ' + label, image=ph)
            add('__current__', 'Current (no change)', (90, 90, 90))
            if os.path.isdir(STOCK_DIR):
                add('__stock__', 'Stock', (200, 200, 200))
            for name, hue, p in colour_presets():
                self.colours[name] = (hue, p)
                add(name, name, preset_rgb(hue, p))
            self.theme_tree.selection_set('__current__')

        def selected_colour(self):
            if self.custom_active():
                return ('custom', self.custom_rgb)
            sel = self.theme_tree.selection()
            return sel[0] if sel and (sel[0] in self.colours or sel[0] == '__stock__') else None

        def simple_skin(self):
            name = self.var_sskin.get()
            for code, n in SKINS:
                if n == name:
                    return code
            return 'S2'

        def simple_key(self):
            return (id(self.sess), self.simple_skin(), self.selected_colour(), self.bg_path, self.var_bright.get())

        def choose_background(self):
            p = filedialog.askopenfilename(title='Home screen background image',
                                           filetypes=[('Images', '*.png *.jpg *.jpeg *.bmp *.gif *.tga *.webp'), ('All files', '*.*')])
            if p:
                self.set_background(p)

        def set_background(self, path):
            self.bg_path = path
            self.lbl_bg.configure(text=os.path.basename(path) if path else 'Stock background',
                                  foreground='#000' if path else '#555')
            self.simple_apply()

        def simple_apply(self):
            if self.var_adv.get() or not self.sess:
                self.simple_status()
                self.simple_preview()
                return
            if self.busy:
                return
            s = self.sess
            key = self._tried = self.simple_key()
            skin, colour, bg = key[1], key[2], key[3]
            bright = dict(BRIGHTNESS).get(key[4], 1.0)

            def work():
                s.mirror_loose = True
                s.skin_accent(skin)
                s.skin_reference(skin)
                if colour == '__stock__':
                    s.apply_stock(skin)
                elif isinstance(colour, tuple):
                    s.apply_custom(skin, colour[1])
                elif colour:
                    s.apply_colour(skin, *self.colours[colour])
                else:
                    s.replacements.clear()
                ncol = len(s.replacements)
                err = None
                if bg:
                    try:
                        s.apply_background(skin, bg, bright)
                    except ToolError as ex:
                        err = str(ex)
                if not err:
                    s._final()
                return key, err, 0, ncol

            def done(res):
                k, err, room, ncol = res
                self._applied = k
                if err:
                    self.log('ERROR: ' + err)
                    messagebox.showerror('Background', err)
                    self.set_background(None)
                    return
                if bg and s.background_index(skin) in s.replacements:
                    self.log('Background in %s: %s' % (self.var_sskin.get(), bg))
                if colour == '__stock__':
                    self.log('Stock in %s: %d image(s) will be restored' % (self.var_sskin.get(), ncol))
                elif colour:
                    label = self.choice_label(colour)
                    self.log('%s in %s: %d image(s) will be recoloured' % (label[0].upper() + label[1:], self.var_sskin.get(), ncol))
                self.simple_status()
                self.simple_preview()
                if self.sess is s and self.simple_key() != k and not self.var_adv.get():
                    self.simple_apply()
            self.task(work, done)

        def simple_status(self):
            colour = self.selected_colour()
            skin_name = self.var_sskin.get()
            self.lbl_now.configure(text='Now: %s theme in this file' % skin_name)
            stock = colour == '__stock__'
            self.lbl_after.configure(text='After patching: ' + self.choice_label(colour))
            if not self.sess:
                text, col = 'Open the VBF file you want to patch, choose the theme and a colour, then press Patch.', '#333'
            else:
                s = self.sess
                s.mirror_loose = True
                n = len(s.replacements)
                centre, cands = s.__dict__.get('_accent', {}).get(self.simple_skin(), (None, None))
                bgk = s.background_index(self.simple_skin())
                has_bg = bool(self.bg_path) and bgk in s.replacements
                n_col = n - (1 if has_bg else 0)
                key = self.simple_key()
                if self._applied != key and (self.busy or key != self._tried or time.monotonic() < self._settle):
                    text, col = 'Updating the preview...', '#333'
                elif n and s.space_text()[0] == 'over':
                    text, col = ('This cannot be stored in the original places of the %s theme images, and nothing '
                                 'else in the file is ever moved to make room, so it cannot be patched.'
                                 % skin_name), '#c00000'
                elif n_col or has_bg:
                    bits = []
                    if n_col:
                        bits.append('%d image(s) will be %s' % (n_col, 'restored to stock' if stock else 'recoloured'))
                    if has_bg:
                        bits.append('the home screen background will be replaced')
                    text = ' and '.join(bits) + '.'
                    text = text[0].upper() + text[1:]
                    text += ' Everything fits exactly where the originals were; nothing else in the file moves.'
                    text, col = text + ' The patched copy is saved as\n%s' % s.default_output(), '#1a7f37'
                elif self.bg_path and bgk is None:
                    text, col = 'The %s theme has no home screen background image in this file.' % skin_name, '#b35900'
                elif stock:
                    text, col = 'The %s theme in this file is already stock.' % skin_name, '#333'
                elif colour and cands is not None and not cands:
                    text, col = 'The %s theme has no accent colour to change in this file.' % skin_name, '#b35900'
                else:
                    text, col = 'Pick a colour or a background on the left.', '#333'
            self.lbl_simple.configure(text=text, fg=col)

        def preview_indices(self):
            s = self.sess
            centre, cands = s.__dict__.get('_accent', {}).get(self.simple_skin(), (None, []))
            out, seen = [], set()
            for k in cands or []:
                fam = re.sub(r'\d+', '#', re.sub(r'_(left|right|center|top|bottom|standalone|mid|ON|OFF|PRS|DIS)(?=[_.])', '', s.names[k]))
                if fam in seen:
                    continue
                seen.add(fam)
                out.append(k)
                if len(out) == 8:
                    break
            return out

        def compose(self, indices, after):
            s = self.sess
            W, H, pad = 760, 250, 10
            im = Image.new('RGBA', (W, H), (20, 20, 20, 255))
            x0 = pad
            bgk = s.background_index(self.simple_skin())
            if bgk is not None:
                blob = s.replacements[bgk][0] if (after and bgk in s.replacements) else s.orig_blobs[bgk]
                try:
                    part = Image.open(io.BytesIO(blob)).convert('RGBA')
                    th = H - 2 * pad
                    part = part.resize((max(1, part.width * th // part.height), th), Image.LANCZOS)
                    frame = Image.new('RGBA', (part.width + 2, part.height + 2), (90, 90, 90, 255))
                    frame.alpha_composite(part, (1, 1))
                    im.alpha_composite(frame, (pad - 1, pad - 1))
                    x0 = pad + part.width + pad + 4
                except Exception:
                    pass
            x, y = x0, pad
            rowh = 0
            live = self._live[1] if (after and self._live and self._live[0] == self.simple_key()) else None
            for k in indices:
                if live is not None and k != bgk:
                    blob = live.get(k, s.orig_blobs[k])
                else:
                    blob = s.replacements[k][0] if (after and k in s.replacements) else s.orig_blobs[k]
                try:
                    part = Image.open(io.BytesIO(blob)).convert('RGBA')
                except Exception:
                    continue
                sc = min(360 / part.width, 110 / part.height, 3)
                if sc < 1:
                    part = part.resize((max(1, int(part.width * sc)), max(1, int(part.height * sc))), Image.LANCZOS)
                elif int(sc) > 1:
                    part = part.resize((part.width * int(sc), part.height * int(sc)), Image.NEAREST)
                if x + part.width > W - pad:
                    x, y, rowh = x0, y + rowh + pad, 0
                if y + part.height > H - pad:
                    break
                im.alpha_composite(part, (x, y))
                x += part.width + pad
                rowh = max(rowh, part.height)
            return im

        def simple_preview(self, only_after=False):
            idx = self.preview_indices() if self.sess else []
            has_bg = bool(self.sess) and self.sess.background_index(self.simple_skin()) is not None
            for cv, after in ((self.cv_now, False), (self.cv_after, True)):
                if only_after and not after:
                    continue
                cv.delete('all')
                w, h = max(cv.winfo_width(), 60), max(cv.winfo_height(), 40)
                if not self.sess:
                    cv.create_text(w // 2, h // 2, text='Open a VBF file to see a preview', fill='#999')
                    continue
                if not idx and not has_bg:
                    cv.create_text(w // 2, h // 2, text='Nothing to show for this theme yet', fill='#999')
                    continue
                im = self.compose(idx, after)
                scale = min((w - 6) / im.width, (h - 6) / im.height)
                im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
                ph = ImageTk.PhotoImage(im)
                self._photos['simple_after' if after else 'simple_now'] = ph
                cv.create_image(w // 2, h // 2, image=ph)

        def log(self, s):
            self.q.put(('log', s))

        def poll(self):
            try:
                while True:
                    kind, payload = self.q.get_nowait()
                    if kind == 'log':
                        self.txt.configure(state='normal')
                        self.txt.insert('end', payload + '\n')
                        self.txt.see('end')
                        self.txt.configure(state='disabled')
                    elif kind == 'done':
                        payload()
            except queue.Empty:
                pass
            self.sync_simple()
            self.root.after(80, self.poll)

        def set_busy(self, busy):
            self.busy = busy
            loaded = self.sess is not None
            self.btn_open.configure(state='disabled' if busy else 'normal')
            for b in (self.btn_extract, self.btn_replace, self.btn_import, self.btn_revert, self.btn_revert_all, self.btn_patch):
                b.configure(state='normal' if (loaded and not busy) else 'disabled')
            for b in (self.btn_patch_simple, self.btn_bg, self.btn_bg_clear):
                b.configure(state='normal' if (loaded and not busy) else 'disabled')
            if busy:
                self.pb.start(12)
            else:
                self.pb.stop()
                self.pb.configure(value=0)

        def task(self, fn, done=None):
            if self.busy:
                return
            self.set_busy(True)

            def work():
                try:
                    res = fn()
                    self.q.put(('done', lambda: (self.set_busy(False), done and done(res))))
                except ToolError as ex:
                    msg = str(ex)
                    self.q.put(('log', 'ERROR: ' + msg))
                    self.q.put(('done', lambda: (self.set_busy(False), messagebox.showerror('SPA Theme Tool', msg))))
                except Exception:
                    tb = traceback.format_exc()
                    self.q.put(('log', tb))
                    self.q.put(('done', lambda: (self.set_busy(False), messagebox.showerror('SPA Theme Tool', tb[-1500:]))))
            threading.Thread(target=work, daemon=True).start()

        def open_vbf(self):
            p = filedialog.askopenfilename(title='Open VBF', filetypes=[('VBF files', '*.vbf'), ('All files', '*.*')])
            if p:
                self.load(p)

        def load(self, path):
            def done(sess):
                self.sess = sess
                self.set_busy(False)
                self.lbl_file.configure(text=sess.path, foreground='#000')
                folders = sess.folders()
                self.cmb_folder.configure(values=['(all folders)'] + folders)
                if self.var_folder.get() not in folders:
                    self.var_folder.set('HomeScreen' if 'HomeScreen' in folders else '(all folders)')
                self.name_idx = {n: k for k, n in enumerate(sess.names)}
                present = [n for c, n in sess.skins_present()]
                self.cmb_sskin.configure(values=present)
                if self.var_sskin.get() not in present and present:
                    self.var_sskin.set('Performance' if 'Performance' in present else present[0])
                self.refresh()
                self.simple_apply()
            self.task(lambda: Session(path, self.log).load(), done)

        def current_folder(self):
            f = self.var_folder.get()
            return None if f.startswith('(') else f

        def refresh(self):
            self.tree.delete(*self.tree.get_children())
            self._photos.clear()
            if not self.sess:
                return
            s = self.sess
            skin = self.skin_keys[self.skin_labels.index(self.var_skin.get())]
            folder = self.current_folder()
            self.visible = s.entries(folder, skin)
            for k in self.visible:
                name = s.names[k]
                shown = name[len(folder) + 1:] if folder else name
                dims = image_dims(s.orig_blobs[k])
                self.tree.insert('', 'end', iid=str(k), text=shown,
                                 values=('%dx%d' % dims if dims else '?', len(s.orig_blobs[k]), self.status(k)),
                                 tags=('replaced',) if k in s.replacements else ())
            self.lbl_count.configure(text='%d image(s) shown' % len(self.visible))
            self.update_counts()
            self.show_preview()

        def status(self, k):
            s = self.sess
            if k in s.replacements:
                blob, src, note = s.replacements[k]
                return 'REPLACED' + ('' if note == 'ok' else ' (%s)' % note)
            return 'also in Skins folder' if s.loose_twins(k) else ''

        def update_rows(self, ks):
            for k in ks:
                if self.tree.exists(str(k)):
                    v = list(self.tree.item(str(k), 'values'))
                    v[2] = self.status(k)
                    self.tree.item(str(k), values=v, tags=('replaced',) if k in self.sess.replacements else ())
            self.update_counts()
            self.show_preview()

        def update_counts(self):
            n = len(self.sess.replacements) if self.sess else 0
            self.lbl_repl.configure(text='%d replacement(s) pending' % n if n else '')
            if not self.sess:
                self.lbl_space.configure(text='')
                return 'ok'
            self.sess.mirror_loose = self.var_mirror.get()
            state, text = self.sess.space_text()
            self.lbl_space.configure(text=text, fg={'ok': '#1a7f37', 'low': '#b35900', 'over': '#c00000'}[state])
            return state

        def warn_if_over(self):
            state, text = self.sess.space_text()
            if state == 'over':
                messagebox.showwarning('Does not fit', text + '.\n\nA replacement has to pack into exactly the bytes '
                                       'the original used; nothing else is moved to make room. Revert it, or use '
                                       'a simpler image (fewer colours, less detail).')

        def selection(self):
            return [int(i) for i in self.tree.selection()]

        def draw(self, cv, blob, slot):
            cv.delete('all')
            bg = {'Dark': '#2a2a2a', 'Black': '#000000', 'Light': '#f2f2f2', 'Magenta': '#ff00ff'}[self.var_bg.get()]
            cv.configure(background=bg)
            if blob is None:
                return
            try:
                im = Image.open(io.BytesIO(blob)).convert('RGBA')
            except Exception as ex:
                cv.create_text(10, 10, anchor='nw', text='Cannot preview: %s' % ex, fill='#c00')
                return
            cw, ch = max(cv.winfo_width() - 8, 50), max(cv.winfo_height() - 8, 50)
            scale = min(cw / im.width, ch / im.height)
            if scale >= 1:
                scale = min(int(scale), 8)
                im = im.resize((im.width * scale, im.height * scale), Image.NEAREST) if scale > 1 else im
            else:
                im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
            ph = ImageTk.PhotoImage(im)
            self._photos[slot] = ph
            cv.create_image(cv.winfo_width() // 2, cv.winfo_height() // 2, image=ph)

        def show_preview(self):
            sel = self.selection() if self.sess else []
            if not sel:
                self.draw(self.cv_orig, None, 'o')
                self.draw(self.cv_new, None, 'n')
                self.lbl_info.configure(text='')
                return
            k = sel[0]
            s = self.sess
            self.draw(self.cv_orig, s.orig_blobs[k], 'o')
            rep = s.replacements.get(k)
            self.draw(self.cv_new, rep[0] if rep else None, 'n')
            info = s.names[k]
            if rep:
                info += '\nReplacement: %s (%d bytes, %s)' % (rep[1], len(rep[0]), rep[2])
            tw = s.loose_twins(k)
            if tw:
                info += '\nLoose copy: ' + ', '.join(tw)
            self.lbl_info.configure(text=info)

        def extract(self):
            if not self.visible:
                return
            default = os.path.splitext(self.sess.path)[0] + '_images'
            d = filedialog.askdirectory(title='Extract %d image(s) into folder' % len(self.visible),
                                        initialdir=os.path.dirname(self.sess.path), mustexist=False) or None
            if not d:
                if not messagebox.askyesno('Extract', 'No folder chosen. Extract to\n%s ?' % default):
                    return
                d = default
            n = self.sess.extract(d, self.visible)
            self.log('Extracted %d image(s) to %s' % (n, d))
            try:
                os.startfile(d)
            except Exception:
                pass

        def replace_selected(self):
            sel = self.selection()
            if not sel or self.busy:
                return
            if len(sel) > 1:
                messagebox.showinfo('Replace', 'Select one image to replace, or use "Import edited folder..." for many.')
                return
            k = sel[0]
            p = filedialog.askopenfilename(title='Replacement for ' + self.sess.names[k],
                                           filetypes=[('Images', '*.png *.jpg *.jpeg *.bmp *.gif *.tga *.webp'), ('All files', '*.*')])
            if not p:
                return
            try:
                did, note = self.sess.set_replacement(k, p, self.var_resize.get())
                self.log('%s: %s' % (self.sess.names[k], ('replacement set (%s)' % note) if did else 'no change (%s)' % note))
            except ToolError as ex:
                messagebox.showerror('Replace', str(ex))
            self.update_rows([k])
            self.warn_if_over()

        def import_folder(self):
            d = filedialog.askdirectory(title='Folder with edited images', initialdir=os.path.dirname(self.sess.path))
            if not d:
                return
            changed, problems = self.sess.import_folder(d, self.visible, self.var_resize.get())
            for k, note in changed:
                self.log('%s: replacement set (%s)' % (self.sess.names[k], note))
            for p in problems:
                self.log('PROBLEM ' + p)
            self.log('Import: %d changed image(s) picked up from %s' % (len(changed), d))
            self.update_rows(self.visible)
            self.warn_if_over()

        def revert_selected(self):
            sel = self.selection()
            for k in sel:
                self.sess.replacements.pop(k, None)
            self.update_rows(sel)

        def revert_all(self):
            ks = list(self.sess.replacements)
            self.sess.replacements.clear()
            self.update_rows(ks)

        def patch(self, simple=False):
            s = self.sess
            if not s or self.busy:
                return
            if simple and self._applied != self.simple_key():
                self._settle = 0.0
                messagebox.showinfo('Patch', 'The preview is still catching up with your last change. Press Patch again in a moment.')
                return
            if not s.replacements:
                messagebox.showinfo('Patch', 'Pick a colour or a background first.' if simple else 'Replace at least one image first.')
                return
            out = s.default_output()
            if os.path.exists(out) and not messagebox.askyesno('Patch', '%s already exists. Overwrite it?' % out):
                return
            s.mirror_loose = True if simple else self.var_mirror.get()
            state, text = s.space_text()
            if state == 'over':
                messagebox.showerror('Cannot patch', text + '.')
                return
            self.task(lambda: s.patch(out), lambda p: messagebox.showinfo('Patch', 'Patched file written and verified:\n' + p))

    root = tk.Tk()
    try:
        ttk.Style().theme_use('vista')
    except Exception:
        pass
    app = App(root)
    root._app = app
    return root


def main(argv=None):
    ap = argparse.ArgumentParser(description='Extract/replace images in a Volvo SPA head-unit application VBF.')
    sub = ap.add_subparsers(dest='cmd')
    for name in ('list', 'extract', 'patch'):
        p = sub.add_parser(name)
        p.add_argument('vbf')
        if name != 'list':
            p.add_argument('dir', help='output folder (extract) or folder with edited images (patch)')
        p.add_argument('--folder', default='HomeScreen', help='archive folder, "" for all (default HomeScreen)')
        p.add_argument('--skin', default=None, help='S0..S3 or none')
        if name == 'patch':
            p.add_argument('--out', default=None)
            p.add_argument('--no-resize', action='store_true')
            p.add_argument('--no-loose', action='store_true')
    g = sub.add_parser('gui')
    g.add_argument('vbf', nargs='?')
    a = ap.parse_args(argv)
    if a.cmd in (None, 'gui'):
        if Image is None:
            print('Pillow is required: pip install pillow')
            return 2
        run_gui(getattr(a, 'vbf', None)).mainloop()
        return 0
    try:
        s = Session(a.vbf).load()
        idx = s.entries(a.folder or None, a.skin)
        if a.cmd == 'list':
            for k in idx:
                dims = image_dims(s.orig_blobs[k])
                print('%-70s %9s %8d %s' % (s.names[k], '%dx%d' % dims if dims else '?', len(s.orig_blobs[k]),
                                            'loose copy' if s.loose_twins(k) else ''))
            print('%d image(s)' % len(idx))
            print(s.space_text()[1])
        elif a.cmd == 'extract':
            print('Extracted %d image(s) to %s' % (s.extract(a.dir, idx), a.dir))
        elif a.cmd == 'patch':
            changed, problems = s.import_folder(a.dir, idx, not a.no_resize)
            for p in problems:
                print('PROBLEM', p)
            print('%d changed image(s) found in %s' % (len(changed), a.dir))
            s.mirror_loose = not a.no_loose
            print(s.space_text()[1])
            s.patch(a.out)
        return 0
    except ToolError as ex:
        print('ERROR:', ex)
        return 1


if __name__ == '__main__':
    sys.exit(main())
