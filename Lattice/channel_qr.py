"""Small offline QR encoder for iLink login URLs, byte mode and EC level L."""

from itertools import groupby, zip_longest


# ISO/IEC 18004. Columns: version, alignment centers, parity bytes per block,
# data bytes in each Reed-Solomon block. Larger versions serve long login URLs.
_SIZES = (
    (1, (), 7, [19]),
    (2, (6, 18), 10, [34]),
    (3, (6, 22), 15, [55]),
    (4, (6, 26), 20, [80]),
    (5, (6, 30), 26, [108]),
    (6, (6, 34), 18, [68, 68]),
    (8, (6, 24, 42), 24, [97, 97]),
    (10, (6, 28, 50), 18, [68, 68, 69, 69]),
    (15, (6, 26, 48, 70), 22, [87] * 5 + [88]),
    (20, (6, 34, 62, 90), 28, [107] * 3 + [108] * 5),
)


def _mul(a, b):
    """Product in GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1."""
    n = 0
    while b:
        if b & 1:
            n ^= a
        a = (a << 1) ^ (0x11D if a & 128 else 0)
        b >>= 1
    return n


def _codewords(payload, version, sizes, degree):
    # 0100 + length + byte data + four zero terminator bits are byte aligned.
    length_bits = 8 if version < 10 else 16
    bits = f"0100{len(payload):0{length_bits}b}" + "".join(f"{b:08b}" for b in payload) + "0000"
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data.extend([236, 17] * ((sum(sizes) - len(data) + 1) // 2))
    generator = [1]
    root = 1
    for _ in range(degree):
        generator = [x ^ _mul(root, y) for x, y in zip(generator + [0], [0] + generator)]
        root = _mul(root, 2)
    blocks, parity = [], []
    for size in sizes:
        block, data = data[:size], data[size:]
        blocks.append(block)
        check = [0] * degree
        for b in block:
            lead = b ^ check[0]
            check = [x ^ _mul(lead, y) for x, y in zip(check[1:] + [0], generator[1:])]
        parity.append(check)
    for group in (blocks, parity):
        for col in zip_longest(*group):
            yield from (n for n in col if n is not None)


def _bch(data, polynomial):
    coded = data << (polynomial.bit_length() - 1)
    remainder = coded
    while remainder.bit_length() >= polynomial.bit_length():
        remainder ^= polynomial << (remainder.bit_length() - polynomial.bit_length())
    return coded | remainder


def _matrix(version, centers, code, mask):
    n = 17 + 4 * version
    grid = [[None] * n for _ in range(n)]
    for x, y in ((3, 3), (3, n - 4), (n - 4, 3)):
        for i in range(max(0, y - 4), min(n, y + 5)):
            for j in range(max(0, x - 4), min(n, x + 5)):
                grid[i][j] = int(max(abs(x - j), abs(y - i)) not in (2, 4))
    for x in centers:
        for y in centers:
            if grid[y][x] is None:
                for i in range(-2, 3):
                    for j in range(-2, 3):
                        grid[y+i][x+j] = int(max(abs(i), abs(j)) != 1)
    for k in range(8, n - 8):
        if grid[k][6] is None:
            grid[k][6] = grid[6][k] = 1 - k % 2
    if version >= 7:
        value = _bch(version, 0x1F25)
        for i in range(18):
            x, y = n - 11 + i % 3, i // 3
            grid[y][x] = grid[x][y] = (value >> i) & 1
    fmt = _bch(8 | mask, 0x537) ^ 0x5412
    for i in range(15):
        row = i if i < 6 else (i + 1 if i < 8 else n - 15 + i)
        col = n - 1 - i if i < 8 else (7 if i == 8 else 14 - i)
        grid[row][8] = grid[8][col] = (fmt >> i) & 1
    grid[n - 8][8] = 1
    bits = iter((byte >> shift) & 1 for byte in code for shift in reversed(range(8)))
    upwards = True
    for right in range(n - 1, 0, -2):
        if right <= 6:
            right -= 1
        for i in range(n):
            y = n - 1 - i if upwards else i
            for x in (right, right - 1):
                if grid[y][x] is None:
                    product = x * y
                    invert = ((x+y) % 2, y % 2, x % 3, (x+y) % 3, (y//2 + x//3) % 2,
                              product % 2 + product % 3, (product % 2 + product % 3) % 2,
                              ((x+y) % 2 + product % 3) % 2)[mask] == 0
                    grid[y][x] = next(bits, 0) ^ invert
        upwards = not upwards
    return grid


def _penalty(matrix):
    total = 0
    for line in matrix + list(zip(*matrix)):
        for _, run in groupby(line):
            size = len(list(run))
            if size >= 5:
                total += size - 2
        s = "".join(map(str, line))
        total += 40 * (s.count("00001011101") + s.count("10111010000"))
    for a, b in zip(matrix, matrix[1:]):
        total += 3 * sum(a[j] == b[j] == a[j-1] == b[j-1] for j in range(1, len(a)))
    cells = len(matrix) ** 2
    return total + 10 * (abs(20 * sum(map(sum, matrix)) - 10 * cells) // cells)


def _encode(text):
    payload = text.encode("utf-8")
    if payload:
        for version, centers, degree, sizes in _SIZES:
            if len(payload) + (2 if version < 10 else 3) <= sum(sizes):
                code = list(_codewords(payload, version, sizes, degree))
                return min((_matrix(version, centers, code, m) for m in range(8)), key=_penalty)
    raise ValueError("二维码内容为空或超过 858 字节，请重新获取。")


def qr_svg(qr: str) -> str:
    """Render QR modules only. The raw login URL never appears in SVG markup."""
    matrix = _encode(qr)
    side = len(matrix) + 8
    paths = []
    for y, row in enumerate(matrix, 4):
        x = 4
        for dark, run in groupby(row):
            width = len(list(run))
            if dark:
                paths.append(f"M{x} {y}h{width}v1h-{width}z")
            x += width
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="296" height="296" '
            f'viewBox="0 0 {side} {side}" shape-rendering="crispEdges">'
            f'<rect width="{side}" height="{side}" fill="white"/>'
            f'<path fill="black" d="{"".join(paths)}"/></svg>')
