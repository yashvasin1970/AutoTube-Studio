package com.autotube.phone;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.zip.Deflater;
import java.util.zip.Inflater;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** Sealing as in phonesync.py: JSON -> zlib -> AES-256-GCM (the kind is authenticated too) -> base64url. */
public final class Box {
    private final byte[] enc;
    private final SecureRandom random = new SecureRandom();

    public Box(byte[] key) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        enc = mac.doFinal("autotube-phone-enc".getBytes(StandardCharsets.UTF_8));
    }

    /** The JSON text sealed by the PC, or "" when it isn't (wrong key or kind, or changed on the way). */
    public String open(String kind, String text) {
        try {
            byte[] raw = Base64.getUrlDecoder().decode(text.trim());
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(enc, "AES"), new GCMParameterSpec(128, raw, 0, 12));
            c.updateAAD(kind.getBytes(StandardCharsets.UTF_8));
            byte[] packed = c.doFinal(raw, 12, raw.length - 12);
            Inflater inflater = new Inflater();
            inflater.setInput(packed);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            while (!inflater.finished()) {
                int n = inflater.inflate(buf);
                if (n == 0 && (inflater.needsInput() || inflater.needsDictionary())) {
                    throw new IllegalStateException("cut short");
                }
                out.write(buf, 0, n);
            }
            inflater.end();
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        } catch (Exception e) {
            return "";
        }
    }

    /** JSON text sealed for the PC (a command). */
    public String seal(String kind, String json) throws Exception {
        Deflater deflater = new Deflater(9);
        deflater.setInput(json.getBytes(StandardCharsets.UTF_8));
        deflater.finish();
        ByteArrayOutputStream packed = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        while (!deflater.finished()) {
            packed.write(buf, 0, deflater.deflate(buf));
        }
        deflater.end();
        byte[] nonce = new byte[12];
        random.nextBytes(nonce);
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(enc, "AES"), new GCMParameterSpec(128, nonce));
        c.updateAAD(kind.getBytes(StandardCharsets.UTF_8));
        byte[] sealed = c.doFinal(packed.toByteArray());
        byte[] all = new byte[nonce.length + sealed.length];
        System.arraycopy(nonce, 0, all, 0, nonce.length);
        System.arraycopy(sealed, 0, all, nonce.length, sealed.length);
        return Base64.getUrlEncoder().encodeToString(all);
    }
}
