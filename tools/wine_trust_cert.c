/*
 * Import a DER X.509 cert into the current-user Root store via crypt32.
 * Wine's certutil.exe is a stub; this is the reliable trust path under Wine.
 *
 * Build: winegcc -o wine_trust_cert.exe.so wine_trust_cert.c -lcrypt32
 * Run:   wine wine_trust_cert.exe.so path\to\cert.cer
 */
#include <windows.h>
#include <wincrypt.h>
#include <stdio.h>

int wmain(int argc, wchar_t **argv)
{
    HANDLE file;
    DWORD size, read;
    BYTE *buf;
    HCERTSTORE store;
    BOOL ok;

    if (argc < 2) {
        fwprintf(stderr, L"usage: wine_trust_cert.exe <cert.cer|.crt>\n");
        return 2;
    }

    file = CreateFileW(argv[1], GENERIC_READ, FILE_SHARE_READ, NULL,
                       OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        fwprintf(stderr, L"open failed: %s (%lu)\n", argv[1], GetLastError());
        return 1;
    }
    size = GetFileSize(file, NULL);
    if (size == INVALID_FILE_SIZE || size == 0 || size > 1024 * 1024) {
        CloseHandle(file);
        fwprintf(stderr, L"bad cert size\n");
        return 1;
    }
    buf = (BYTE *)HeapAlloc(GetProcessHeap(), 0, size);
    if (!buf) {
        CloseHandle(file);
        return 1;
    }
    if (!ReadFile(file, buf, size, &read, NULL) || read != size) {
        HeapFree(GetProcessHeap(), 0, buf);
        CloseHandle(file);
        fwprintf(stderr, L"read failed\n");
        return 1;
    }
    CloseHandle(file);

    /* CURRENT_USER Root — no admin, survives Wine Root special-casing of HKLM. */
    store = CertOpenSystemStoreW(0, L"ROOT");
    if (!store) {
        HeapFree(GetProcessHeap(), 0, buf);
        fwprintf(stderr, L"CertOpenSystemStore ROOT failed (%lu)\n", GetLastError());
        return 1;
    }
    ok = CertAddEncodedCertificateToStore(
        store,
        X509_ASN_ENCODING | PKCS_7_ASN_ENCODING,
        buf,
        size,
        CERT_STORE_ADD_REPLACE_EXISTING,
        NULL);
    if (!ok) {
        fwprintf(stderr, L"CertAddEncodedCertificateToStore failed (%lu)\n", GetLastError());
        CertCloseStore(store, 0);
        HeapFree(GetProcessHeap(), 0, buf);
        return 1;
    }
    /* Also try local-machine Root (may fail without elevation — ignore). */
    {
        HCERTSTORE lm = CertOpenStore(
            CERT_STORE_PROV_SYSTEM_W, 0, 0,
            CERT_SYSTEM_STORE_LOCAL_MACHINE | CERT_STORE_OPEN_EXISTING_FLAG,
            L"ROOT");
        if (lm) {
            CertAddEncodedCertificateToStore(
                lm, X509_ASN_ENCODING | PKCS_7_ASN_ENCODING, buf, size,
                CERT_STORE_ADD_REPLACE_EXISTING, NULL);
            CertCloseStore(lm, 0);
        }
    }
    CertCloseStore(store, 0);
    HeapFree(GetProcessHeap(), 0, buf);
    wprintf(L"trusted: %s\n", argv[1]);
    return 0;
}
