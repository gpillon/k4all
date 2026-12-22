/*
 * SHA-256, pinned with the standard vectors and one past a block.
 */

import { sha256Hex } from './sha256';

describe('sha256Hex', () => {
  it('gives the standard digests', () => {
    expect(sha256Hex('')).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
    expect(sha256Hex('abc')).toBe(
      'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
    );
    expect(sha256Hex('a'.repeat(1000))).toBe(
      '41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3'
    );
    // UTF-8, as Go hashes a string's bytes.
    expect(sha256Hex('bond-ä')).toBe(
      '73dae2fa15a78a0b8b616181cc21aafc23d557e89c73ccd85af5be83ec35ed60'
    );
  });
});
