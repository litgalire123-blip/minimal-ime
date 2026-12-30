// MinimalIME_TSF.cpp — Native Windows 10/11 TSF (Text Services Framework) COM IME DLL
// Connects over Named Pipe (\\.\pipe\MinimalIME_TSF_v1) to MinimalIME.exe (Qwen3 + 1M Lexicon + White/Gray UI).

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <msctf.h>
#include <olectl.h>
#include <strsafe.h>
#include <string>
#include <vector>
#include <atomic>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "uuid.lib")

// {7F4E9A12-5B3C-4D8E-9A21-6C8F3E1D4B01}
static const CLSID CLSID_MinimalIME =
    { 0x7f4e9a12, 0x5b3c, 0x4d8e, { 0x9a, 0x21, 0x6c, 0x8f, 0x3e, 0x1d, 0x4b, 0x01 } };

// {7F4E9A12-5B3C-4D8E-9A21-6C8F3E1D4B02}
static const GUID GUID_Profile_MinimalIME =
    { 0x7f4e9a12, 0x5b3c, 0x4d8e, { 0x9a, 0x21, 0x6c, 0x8f, 0x3e, 0x1d, 0x4b, 0x02 } };

static const wchar_t* kPipeName = L"\\\\.\\pipe\\MinimalIME_TSF_v1";
static const wchar_t* kImeDisplayName = L"\x6781\x7B80\x8F93\x5165\x6CD5"; // 极简输入法
static const LANGID kLangId = MAKELANGID(LANG_CHINESE, SUBLANG_CHINESE_SIMPLIFIED); // 0x0804

static HINSTANCE g_hInst = nullptr;
static std::atomic<LONG> g_dllRefCount{ 0 };

// ---------------------------------------------------------------------------
// UTF-8 <-> UTF-16 & Minimal JSON Helpers (zero external C++ dependencies)
// ---------------------------------------------------------------------------
static std::wstring Utf8ToWide(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    if (n <= 0) return L"";
    std::wstring out(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &out[0], n);
    return out;
}

static std::string ExtractJsonString(const std::string& json, const std::string& key) {
    std::string pat = "\"" + key + "\"";
    size_t pos = json.find(pat);
    if (pos == std::string::npos) return "";
    pos = json.find(':', pos + pat.size());
    if (pos == std::string::npos) return "";
    pos = json.find('"', pos + 1);
    if (pos == std::string::npos) return "";
    ++pos;
    std::string out;
    while (pos < json.size()) {
        char c = json[pos++];
        if (c == '"') break;
        if (c == '\\' && pos < json.size()) {
            char esc = json[pos++];
            switch (esc) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u':
                    if (pos + 4 <= json.size()) {
                        unsigned int cp = 0;
                        for (int k = 0; k < 4; ++k) {
                            char h = json[pos + k];
                            cp <<= 4;
                            if (h >= '0' && h <= '9') cp |= (h - '0');
                            else if (h >= 'a' && h <= 'f') cp |= (h - 'a' + 10);
                            else if (h >= 'A' && h <= 'F') cp |= (h - 'A' + 10);
                        }
                        pos += 4;
                        if (cp < 0x80) {
                            out.push_back((char)cp);
                        } else if (cp < 0x800) {
                            out.push_back((char)(0xC0 | (cp >> 6)));
                            out.push_back((char)(0x80 | (cp & 0x3F)));
                        } else {
                            out.push_back((char)(0xE0 | (cp >> 12)));
                            out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
                            out.push_back((char)(0x80 | (cp & 0x3F)));
                        }
                    }
                    break;
                default: out.push_back(esc); break;
            }
        } else {
            out.push_back(c);
        }
    }
    return out;
}

static std::wstring GetDllDir() {
    wchar_t buf[MAX_PATH] = {};
    GetModuleFileNameW(g_hInst, buf, MAX_PATH);
    std::wstring p(buf);
    size_t slash = p.find_last_of(L"\\/");
    return (slash != std::wstring::npos) ? p.substr(0, slash) : L"";
}

static void TryAutoLaunchBackendOnce() {
    static ULONGLONG lastTry = 0;
    ULONGLONG now = GetTickCount64();
    if (now - lastTry < 4000) return;
    lastTry = now;

    std::wstring exe = GetDllDir() + L"\\MinimalIME.exe";
    if (GetFileAttributesW(exe.c_str()) == INVALID_FILE_ATTRIBUTES) return;

    std::wstring cmd = L"\"" + exe + L"\" --minimized";
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> cmdBuf(cmd.begin(), cmd.end());
    cmdBuf.push_back(L'\0');
    if (CreateProcessW(nullptr, cmdBuf.data(), nullptr, nullptr, FALSE, DETACHED_PROCESS, nullptr, GetDllDir().c_str(), &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
}

// Persistent per-thread Named Pipe client helper
class PipeClient {
public:
    ~PipeClient() { Close(); }

    void Close() {
        if (m_pipe != INVALID_HANDLE_VALUE) {
            CloseHandle(m_pipe);
            m_pipe = INVALID_HANDLE_VALUE;
        }
    }

    bool SendAndRecv(const std::string& reqLine, std::string& respOut) {
        if (!EnsureConnected()) {
            TryAutoLaunchBackendOnce();
            return false;
        }
        std::string line = reqLine + "\n";
        DWORD written = 0;
        if (!WriteFile(m_pipe, line.data(), (DWORD)line.size(), &written, nullptr)) {
            Close();
            if (!EnsureConnected()) return false;
            if (!WriteFile(m_pipe, line.data(), (DWORD)line.size(), &written, nullptr)) {
                Close();
                return false;
            }
        }
        respOut.clear();
        char ch[512];
        DWORD nread = 0;
        while (ReadFile(m_pipe, ch, sizeof(ch), &nread, nullptr) && nread > 0) {
            respOut.append(ch, nread);
            if (respOut.find('\n') != std::string::npos) break;
        }
        if (respOut.empty()) {
            Close();
            return false;
        }
        return true;
    }

private:
    bool EnsureConnected() {
        if (m_pipe != INVALID_HANDLE_VALUE) return true;
        m_pipe = CreateFileW(kPipeName, GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
        if (m_pipe == INVALID_HANDLE_VALUE) {
            if (GetLastError() == ERROR_PIPE_BUSY) {
                if (WaitNamedPipeW(kPipeName, 120)) {
                    m_pipe = CreateFileW(kPipeName, GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
                }
            }
        }
        return m_pipe != INVALID_HANDLE_VALUE;
    }

    HANDLE m_pipe = INVALID_HANDLE_VALUE;
};

// Forward declaration
class MinimalTextService;

enum class EditOp {
    Compose,
    Commit,
    Cancel,
};

// ---------------------------------------------------------------------------
// TSF Edit Session for Updating / Committing / Cancelling Composition Text
// ---------------------------------------------------------------------------
class MinimalEditSession : public ITfEditSession {
public:
    MinimalEditSession(MinimalTextService* svc, ITfContext* ctx, EditOp op, std::wstring text, std::wstring remain = L"")
        : m_ref(1), m_svc(svc), m_ctx(ctx), m_op(op), m_text(std::move(text)), m_remain(std::move(remain)) {
        if (m_ctx) m_ctx->AddRef();
    }
    ~MinimalEditSession() {
        if (m_ctx) m_ctx->Release();
    }

    STDMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_INVALIDARG;
        *ppv = nullptr;
        if (IsEqualIID(riid, IID_IUnknown) || IsEqualIID(riid, IID_ITfEditSession)) {
            *ppv = static_cast<ITfEditSession*>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }
    STDMETHODIMP_(ULONG) AddRef() override { return ++m_ref; }
    STDMETHODIMP_(ULONG) Release() override {
        LONG r = --m_ref;
        if (r == 0) delete this;
        return r;
    }
    STDMETHODIMP DoEditSession(TfEditCookie ec) override;

private:
    std::atomic<LONG> m_ref;
    MinimalTextService* m_svc;
    ITfContext* m_ctx;
    EditOp m_op;
    std::wstring m_text;
    std::wstring m_remain;
};

// ---------------------------------------------------------------------------
// Main TSF Text Input Processor
// ---------------------------------------------------------------------------
class MinimalTextService : public ITfTextInputProcessorEx,
                           public ITfThreadMgrEventSink,
                           public ITfKeyEventSink,
                           public ITfCompositionSink {
public:
    MinimalTextService() : m_ref(1) {
        ++g_dllRefCount;
    }
    ~MinimalTextService() {
        --g_dllRefCount;
    }

    // IUnknown
    STDMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_INVALIDARG;
        *ppv = nullptr;
        if (IsEqualIID(riid, IID_IUnknown) || IsEqualIID(riid, IID_ITfTextInputProcessor) || IsEqualIID(riid, IID_ITfTextInputProcessorEx)) {
            *ppv = static_cast<ITfTextInputProcessorEx*>(this);
        } else if (IsEqualIID(riid, IID_ITfThreadMgrEventSink)) {
            *ppv = static_cast<ITfThreadMgrEventSink*>(this);
        } else if (IsEqualIID(riid, IID_ITfKeyEventSink)) {
            *ppv = static_cast<ITfKeyEventSink*>(this);
        } else if (IsEqualIID(riid, IID_ITfCompositionSink)) {
            *ppv = static_cast<ITfCompositionSink*>(this);
        } else {
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }
    STDMETHODIMP_(ULONG) AddRef() override { return ++m_ref; }
    STDMETHODIMP_(ULONG) Release() override {
        LONG r = --m_ref;
        if (r == 0) delete this;
        return r;
    }

    // ITfTextInputProcessor / Ex
    STDMETHODIMP Activate(ITfThreadMgr* ptim, TfClientId tid) override {
        return ActivateEx(ptim, tid, 0);
    }

    STDMETHODIMP ActivateEx(ITfThreadMgr* ptim, TfClientId tid, DWORD /*dwFlags*/) override {
        m_threadMgr = ptim;
        if (m_threadMgr) m_threadMgr->AddRef();
        m_clientId = tid;
        m_cnMode = true;
        m_composing = false;
        m_shiftTapOnly = false;

        // Advise ThreadMgrEventSink
        ITfSource* src = nullptr;
        if (m_threadMgr && SUCCEEDED(m_threadMgr->QueryInterface(IID_ITfSource, (void**)&src))) {
            src->AdviseSink(IID_ITfThreadMgrEventSink, static_cast<ITfThreadMgrEventSink*>(this), &m_threadMgrSinkCookie);
            src->Release();
        }

        // Advise KeyEventSink
        ITfKeystrokeMgr* km = nullptr;
        if (m_threadMgr && SUCCEEDED(m_threadMgr->QueryInterface(IID_ITfKeystrokeMgr, (void**)&km))) {
            km->AdviseKeyEventSink(m_clientId, static_cast<ITfKeyEventSink*>(this), TRUE);
            km->Release();
        }
        return S_OK;
    }

    STDMETHODIMP Deactivate() override {
        std::string ignored;
        m_pipe.SendAndRecv("{\"op\":\"deactivate\"}", ignored);
        m_pipe.Close();

        if (m_composition) {
            m_composition->Release();
            m_composition = nullptr;
        }
        m_composing = false;

        if (m_threadMgr) {
            ITfKeystrokeMgr* km = nullptr;
            if (SUCCEEDED(m_threadMgr->QueryInterface(IID_ITfKeystrokeMgr, (void**)&km))) {
                km->UnadviseKeyEventSink(m_clientId);
                km->Release();
            }
            if (m_threadMgrSinkCookie != TF_INVALID_COOKIE) {
                ITfSource* src = nullptr;
                if (SUCCEEDED(m_threadMgr->QueryInterface(IID_ITfSource, (void**)&src))) {
                    src->UnadviseSink(m_threadMgrSinkCookie);
                    src->Release();
                }
                m_threadMgrSinkCookie = TF_INVALID_COOKIE;
            }
            m_threadMgr->Release();
            m_threadMgr = nullptr;
        }
        m_clientId = TF_CLIENTID_NULL;
        return S_OK;
    }

    // ITfThreadMgrEventSink
    STDMETHODIMP OnInitDocumentMgr(ITfDocumentMgr*) override { return S_OK; }
    STDMETHODIMP OnUninitDocumentMgr(ITfDocumentMgr*) override { return S_OK; }
    STDMETHODIMP OnSetFocus(ITfDocumentMgr* pdimFocus, ITfDocumentMgr* /*pdimPrev*/) override {
        if (!pdimFocus) {
            std::string ignored;
            m_pipe.SendAndRecv("{\"op\":\"blur\"}", ignored);
            m_composing = false;
        }
        return S_OK;
    }
    STDMETHODIMP OnPushContext(ITfContext*) override { return S_OK; }
    STDMETHODIMP OnPopContext(ITfContext*) override { return S_OK; }

    // ITfCompositionSink
    STDMETHODIMP OnCompositionTerminated(TfEditCookie /*ecWrite*/, ITfComposition* /*pComp*/) override {
        if (m_composition) {
            m_composition->Release();
            m_composition = nullptr;
        }
        m_composing = false;
        std::string ignored;
        m_pipe.SendAndRecv("{\"op\":\"cancel\"}", ignored);
        return S_OK;
    }

    // ITfKeyEventSink
    STDMETHODIMP OnSetFocus(BOOL fForeground) override {
        if (!fForeground) {
            std::string ignored;
            m_pipe.SendAndRecv("{\"op\":\"blur\"}", ignored);
            m_composing = false;
        }
        return S_OK;
    }

    static bool IsModifierDown(int vk) { return (GetKeyState(vk) & 0x8000) != 0; }
    static bool IsCapsLockOn() { return (GetKeyState(VK_CAPITAL) & 0x0001) != 0; }

    bool ShouldEatKeyDown(WPARAM wParam) const {
        if (IsModifierDown(VK_CONTROL) || IsModifierDown(VK_MENU) || IsModifierDown(VK_LWIN) || IsModifierDown(VK_RWIN)) {
            return false;
        }
        if (!m_cnMode) return false;

        bool shift = IsModifierDown(VK_SHIFT);
        UINT vk = (UINT)wParam;

        // Letters a-z without Shift/CapsLock
        if (vk >= 'A' && vk <= 'Z' && !shift && !IsCapsLockOn()) return true;

        // Keys while composing
        if (m_composing) {
            if (vk == VK_BACK || vk == VK_SPACE || vk == VK_RETURN || vk == VK_ESCAPE ||
                vk == VK_LEFT || vk == VK_RIGHT || vk == VK_TAB) {
                return true;
            }
            if (!shift && (vk == VK_OEM_PLUS || vk == VK_OEM_MINUS || vk == VK_OEM_7)) return true;
            if (!shift && vk >= '1' && vk <= '9') return true;
        }

        // Chinese punctuation
        if (!shift && (vk == VK_OEM_COMMA || vk == VK_OEM_PERIOD || vk == VK_OEM_1 || vk == VK_OEM_4 || vk == VK_OEM_6)) {
            return true;
        }
        if (shift && (vk == '1' || vk == '9' || vk == '0' || vk == VK_OEM_1 || vk == VK_OEM_2 ||
                      vk == VK_OEM_COMMA || vk == VK_OEM_PERIOD || vk == VK_OEM_7)) {
            return true;
        }
        return false;
    }

    STDMETHODIMP OnTestKeyDown(ITfContext* /*pic*/, WPARAM wParam, LPARAM /*lParam*/, BOOL* pfEaten) override {
        if (!pfEaten) return E_INVALIDARG;
        if (wParam == VK_SHIFT || wParam == VK_LSHIFT || wParam == VK_RSHIFT) {
            if (!IsModifierDown(VK_CONTROL) && !IsModifierDown(VK_MENU)) {
                m_shiftTapOnly = true;
            }
            *pfEaten = FALSE;
            return S_OK;
        }
        m_shiftTapOnly = false;
        *pfEaten = ShouldEatKeyDown(wParam) ? TRUE : FALSE;
        return S_OK;
    }

    STDMETHODIMP OnTestKeyUp(ITfContext* /*pic*/, WPARAM wParam, LPARAM /*lParam*/, BOOL* pfEaten) override {
        if (!pfEaten) return E_INVALIDARG;
        if ((wParam == VK_SHIFT || wParam == VK_LSHIFT || wParam == VK_RSHIFT) && m_shiftTapOnly) {
            m_shiftTapOnly = false;
            m_cnMode = !m_cnMode;
            if (!m_cnMode && m_composing) {
                // Cancel any active composition on switch to EN
                m_composing = false;
            }
            std::string req = std::string("{\"op\":\"mode\",\"cn\":") + (m_cnMode ? "true" : "false") + "}";
            std::string ignored;
            m_pipe.SendAndRecv(req, ignored);
        }
        *pfEaten = FALSE;
        return S_OK;
    }

    STDMETHODIMP OnKeyUp(ITfContext* /*pic*/, WPARAM /*wParam*/, LPARAM /*lParam*/, BOOL* pfEaten) override {
        if (pfEaten) *pfEaten = FALSE;
        return S_OK;
    }

    STDMETHODIMP OnPreservedKey(ITfContext*, REFGUID, BOOL* pfEaten) override {
        if (pfEaten) *pfEaten = FALSE;
        return S_OK;
    }

    STDMETHODIMP OnKeyDown(ITfContext* pic, WPARAM wParam, LPARAM /*lParam*/, BOOL* pfEaten) override {
        if (!pfEaten) return E_INVALIDARG;
        if (!ShouldEatKeyDown(wParam)) {
            if (wParam == VK_BACK && !m_composing && m_cnMode) {
                HWND fg = GetForegroundWindow();
                std::string req = "{\"op\":\"backspace_ctx\",\"hwnd\":" + std::to_string((unsigned long long)(uintptr_t)fg) + "}";
                std::string ignored;
                m_pipe.SendAndRecv(req, ignored);
            }
            *pfEaten = FALSE;
            return S_OK;
        }

        HWND fg = GetForegroundWindow();
        bool shift = IsModifierDown(VK_SHIFT);

        // Try Win32 caret rect as an immediate hint for key #1 before GetTextExt runs
        RECT hintRc{};
        bool hasHint = m_hasCaretRect;
        if (hasHint) {
            hintRc = m_lastCaretRect;
        } else if (fg) {
            DWORD tid = GetWindowThreadProcessId(fg, nullptr);
            GUITHREADINFO gti{};
            gti.cbSize = sizeof(gti);
            if (GetGUIThreadInfo(tid, &gti) && gti.hwndCaret &&
                (gti.rcCaret.right > gti.rcCaret.left || gti.rcCaret.bottom > gti.rcCaret.top)) {
                POINT pt1{ gti.rcCaret.left, gti.rcCaret.top };
                POINT pt2{ gti.rcCaret.right, gti.rcCaret.bottom };
                if (ClientToScreen(gti.hwndCaret, &pt1) && ClientToScreen(gti.hwndCaret, &pt2)) {
                    hintRc = { pt1.x, pt1.y, pt2.x, pt2.y };
                    hasHint = true;
                }
            }
        }

        std::string req = "{\"op\":\"key\",\"vk\":" + std::to_string((unsigned int)wParam) +
                          ",\"shift\":" + (shift ? "1" : "0") +
                          ",\"hwnd\":" + std::to_string((unsigned long long)(uintptr_t)fg);
        if (hasHint) {
            req += ",\"cx\":" + std::to_string(hintRc.left) +
                   ",\"ct\":" + std::to_string(hintRc.top) +
                   ",\"cb\":" + std::to_string(hintRc.bottom);
        }
        req += "}";

        std::string resp;
        if (!m_pipe.SendAndRecv(req, resp)) {
            *pfEaten = FALSE;
            return S_OK;
        }

        std::string action = ExtractJsonString(resp, "action");
        if (action == "pass") {
            *pfEaten = FALSE;
            return S_OK;
        }

        *pfEaten = TRUE;
        if (action == "compose") {
            std::wstring text = Utf8ToWide(ExtractJsonString(resp, "text"));
            RunEditSession(pic, EditOp::Compose, text);
            SendCaretRectIfValid();
        } else if (action == "commit") {
            std::wstring text = Utf8ToWide(ExtractJsonString(resp, "text"));
            std::wstring remain = Utf8ToWide(ExtractJsonString(resp, "remain"));
            RunEditSession(pic, EditOp::Commit, text, remain);
            if (!remain.empty()) {
                SendCaretRectIfValid();
            } else {
                m_hasCaretRect = false;
            }
        } else if (action == "cancel") {
            RunEditSession(pic, EditOp::Cancel, L"");
            m_hasCaretRect = false;
        }
        return S_OK;
    }

    // Internal helpers invoked by MinimalEditSession
    HRESULT HandleEdit(TfEditCookie ec, ITfContext* ctx, EditOp op, const std::wstring& text, const std::wstring& remain) {
        if (!ctx) return S_OK;

        if (op == EditOp::Cancel) {
            if (m_composition) {
                ITfRange* rng = nullptr;
                if (SUCCEEDED(m_composition->GetRange(&rng)) && rng) {
                    rng->SetText(ec, 0, L"", 0);
                    rng->Release();
                }
                m_composition->EndComposition(ec);
                m_composition->Release();
                m_composition = nullptr;
            }
            m_composing = false;
            m_hasCaretRect = false;
            return S_OK;
        }

        if (!m_composition) {
            ITfInsertAtSelection* insertSel = nullptr;
            ITfContextComposition* ctxComp = nullptr;
            if (SUCCEEDED(ctx->QueryInterface(IID_ITfInsertAtSelection, (void**)&insertSel)) &&
                SUCCEEDED(ctx->QueryInterface(IID_ITfContextComposition, (void**)&ctxComp))) {
                ITfRange* insertRange = nullptr;
                if (SUCCEEDED(insertSel->InsertTextAtSelection(ec, TF_IAS_QUERYONLY, nullptr, 0, &insertRange)) && insertRange) {
                    ctxComp->StartComposition(ec, insertRange, static_cast<ITfCompositionSink*>(this), &m_composition);
                    insertRange->Release();
                }
            }
            if (insertSel) insertSel->Release();
            if (ctxComp) ctxComp->Release();
        }

        if (!m_composition) {
            m_composing = false;
            return S_OK;
        }

        ITfRange* range = nullptr;
        if (FAILED(m_composition->GetRange(&range)) || !range) {
            return S_OK;
        }

        if (op == EditOp::Compose) {
            range->SetText(ec, 0, text.c_str(), (LONG)text.size());
            ITfRange* caretRng = nullptr;
            if (SUCCEEDED(range->Clone(&caretRng)) && caretRng) {
                caretRng->Collapse(ec, TF_ANCHOR_END);
                TF_SELECTION sel{};
                sel.range = caretRng;
                sel.style.ase = TF_AE_NONE;
                sel.style.fInterimChar = FALSE;
                ctx->SetSelection(ec, 1, &sel);
                caretRng->Release();
            }
            // Query exact screen coordinates of live composition text via TSF ITfContextView::GetTextExt!
            ITfContextView* view = nullptr;
            if (SUCCEEDED(ctx->GetActiveView(&view)) && view) {
                RECT rc{};
                BOOL clipped = FALSE;
                if (SUCCEEDED(view->GetTextExt(ec, range, &rc, &clipped)) &&
                    (rc.right > rc.left || rc.bottom > rc.top)) {
                    m_lastCaretRect = rc;
                    m_hasCaretRect = true;
                }
                view->Release();
            }
            m_composing = !text.empty();
        } else if (op == EditOp::Commit) {
            range->SetText(ec, 0, text.c_str(), (LONG)text.size());
            ITfRange* endRng = nullptr;
            if (SUCCEEDED(range->Clone(&endRng)) && endRng) {
                endRng->Collapse(ec, TF_ANCHOR_END);
                TF_SELECTION sel{};
                sel.range = endRng;
                sel.style.ase = TF_AE_NONE;
                sel.style.fInterimChar = FALSE;
                ctx->SetSelection(ec, 1, &sel);
                endRng->Release();
            }
            m_composition->EndComposition(ec);
            m_composition->Release();
            m_composition = nullptr;
            m_composing = false;

            if (!remain.empty()) {
                HandleEdit(ec, ctx, EditOp::Compose, remain, L"");
            }
        }

        range->Release();
        return S_OK;
    }

private:
    void SendCaretRectIfValid() {
        if (!m_hasCaretRect) return;
        std::string creq = "{\"op\":\"caret\",\"x\":" + std::to_string(m_lastCaretRect.left) +
                           ",\"top\":" + std::to_string(m_lastCaretRect.top) +
                           ",\"bottom\":" + std::to_string(m_lastCaretRect.bottom) + "}";
        std::string ignored;
        m_pipe.SendAndRecv(creq, ignored);
    }

    void RunEditSession(ITfContext* pic, EditOp op, const std::wstring& text, const std::wstring& remain = L"") {
        if (!pic) return;
        MinimalEditSession* ses = new MinimalEditSession(this, pic, op, text, remain);
        HRESULT hrSes = S_OK;
        pic->RequestEditSession(m_clientId, ses, TF_ES_SYNC | TF_ES_READWRITE, &hrSes);
        ses->Release();
    }

    std::atomic<LONG> m_ref;
    ITfThreadMgr* m_threadMgr = nullptr;
    TfClientId m_clientId = TF_CLIENTID_NULL;
    DWORD m_threadMgrSinkCookie = TF_INVALID_COOKIE;
    ITfComposition* m_composition = nullptr;
    PipeClient m_pipe;
    RECT m_lastCaretRect{};
    bool m_hasCaretRect = false;
    bool m_cnMode = true;
    bool m_composing = false;
    bool m_shiftTapOnly = false;
};

STDMETHODIMP MinimalEditSession::DoEditSession(TfEditCookie ec) {
    return m_svc->HandleEdit(ec, m_ctx, m_op, m_text, m_remain);
}

// ---------------------------------------------------------------------------
// COM Class Factory
// ---------------------------------------------------------------------------
class MinimalClassFactory : public IClassFactory {
public:
    MinimalClassFactory() : m_ref(1) { ++g_dllRefCount; }
    ~MinimalClassFactory() { --g_dllRefCount; }

    STDMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_INVALIDARG;
        *ppv = nullptr;
        if (IsEqualIID(riid, IID_IUnknown) || IsEqualIID(riid, IID_IClassFactory)) {
            *ppv = static_cast<IClassFactory*>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }
    STDMETHODIMP_(ULONG) AddRef() override { return ++m_ref; }
    STDMETHODIMP_(ULONG) Release() override {
        LONG r = --m_ref;
        if (r == 0) delete this;
        return r;
    }
    STDMETHODIMP CreateInstance(IUnknown* pUnkOuter, REFIID riid, void** ppv) override {
        if (pUnkOuter) return CLASS_E_NOAGGREGATION;
        MinimalTextService* svc = new MinimalTextService();
        HRESULT hr = svc->QueryInterface(riid, ppv);
        svc->Release();
        return hr;
    }
    STDMETHODIMP LockServer(BOOL fLock) override {
        if (fLock) ++g_dllRefCount;
        else --g_dllRefCount;
        return S_OK;
    }

private:
    std::atomic<LONG> m_ref;
};

// ---------------------------------------------------------------------------
// DLL Exports & Registration (regsvr32)
// ---------------------------------------------------------------------------
static std::wstring ClsidToStr(REFCLSID clsid) {
    wchar_t buf[64] = {};
    StringFromGUID2(clsid, buf, 64);
    return buf;
}

static bool RegisterComServer() {
    wchar_t dllPath[MAX_PATH] = {};
    if (!GetModuleFileNameW(g_hInst, dllPath, MAX_PATH)) return false;

    std::wstring keyPath = L"CLSID\\" + ClsidToStr(CLSID_MinimalIME);
    HKEY hk = nullptr;
    if (RegCreateKeyExW(HKEY_CLASSES_ROOT, keyPath.c_str(), 0, nullptr, 0, KEY_WRITE, nullptr, &hk, nullptr) != ERROR_SUCCESS) {
        return false;
    }
    RegSetValueExW(hk, nullptr, 0, REG_SZ, (const BYTE*)kImeDisplayName, (DWORD)((wcslen(kImeDisplayName) + 1) * sizeof(wchar_t)));

    HKEY hkInproc = nullptr;
    if (RegCreateKeyExW(hk, L"InprocServer32", 0, nullptr, 0, KEY_WRITE, nullptr, &hkInproc, nullptr) == ERROR_SUCCESS) {
        RegSetValueExW(hkInproc, nullptr, 0, REG_SZ, (const BYTE*)dllPath, (DWORD)((wcslen(dllPath) + 1) * sizeof(wchar_t)));
        const wchar_t* model = L"Apartment";
        RegSetValueExW(hkInproc, L"ThreadingModel", 0, REG_SZ, (const BYTE*)model, (DWORD)((wcslen(model) + 1) * sizeof(wchar_t)));
        RegCloseKey(hkInproc);
    }
    RegCloseKey(hk);
    return true;
}

static void UnregisterComServer() {
    std::wstring keyPath = L"CLSID\\" + ClsidToStr(CLSID_MinimalIME);
    RegDeleteTreeW(HKEY_CLASSES_ROOT, keyPath.c_str());
}

static const GUID* kCategories[] = {
    &GUID_TFCAT_TIP_KEYBOARD,
    &GUID_TFCAT_TIPCAP_IMMERSIVESUPPORT,
    &GUID_TFCAT_TIPCAP_SYSTRAYSUPPORT,
    &GUID_TFCAT_TIPCAP_UIELEMENTENABLED,
    &GUID_TFCAT_TIPCAP_COMLESS,
    &GUID_TFCAT_TIPCAP_INPUTMODECOMPARTMENT,
};

STDAPI DllRegisterServer() {
    if (!RegisterComServer()) return E_FAIL;

    HRESULT hrCo = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    bool needUninit = SUCCEEDED(hrCo);

    ITfInputProcessorProfileMgr* profMgr = nullptr;
    HRESULT hr = CoCreateInstance(CLSID_TF_InputProcessorProfiles, nullptr, CLSCTX_INPROC_SERVER, IID_ITfInputProcessorProfileMgr, (void**)&profMgr);
    if (SUCCEEDED(hr) && profMgr) {
        std::wstring iconPath = GetDllDir() + L"\\MinimalIME.exe";
        if (GetFileAttributesW(iconPath.c_str()) == INVALID_FILE_ATTRIBUTES) {
            wchar_t dllPath[MAX_PATH] = {};
            GetModuleFileNameW(g_hInst, dllPath, MAX_PATH);
            iconPath = dllPath;
        }
        hr = profMgr->RegisterProfile(
            CLSID_MinimalIME,
            kLangId,
            GUID_Profile_MinimalIME,
            kImeDisplayName,
            (ULONG)wcslen(kImeDisplayName),
            iconPath.c_str(),
            (ULONG)iconPath.size(),
            0,
            nullptr,
            0,
            TRUE,
            0
        );
        profMgr->Release();
    }

    ITfCategoryMgr* catMgr = nullptr;
    if (SUCCEEDED(hr) && SUCCEEDED(CoCreateInstance(CLSID_TF_CategoryMgr, nullptr, CLSCTX_INPROC_SERVER, IID_ITfCategoryMgr, (void**)&catMgr)) && catMgr) {
        for (const GUID* cat : kCategories) {
            catMgr->RegisterCategory(CLSID_MinimalIME, *cat, CLSID_MinimalIME);
        }
        catMgr->Release();
    }

    if (needUninit) CoUninitialize();
    return SUCCEEDED(hr) ? S_OK : hr;
}

STDAPI DllUnregisterServer() {
    HRESULT hrCo = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    bool needUninit = SUCCEEDED(hrCo);

    ITfCategoryMgr* catMgr = nullptr;
    if (SUCCEEDED(CoCreateInstance(CLSID_TF_CategoryMgr, nullptr, CLSCTX_INPROC_SERVER, IID_ITfCategoryMgr, (void**)&catMgr)) && catMgr) {
        for (const GUID* cat : kCategories) {
            catMgr->UnregisterCategory(CLSID_MinimalIME, *cat, CLSID_MinimalIME);
        }
        catMgr->Release();
    }

    ITfInputProcessorProfileMgr* profMgr = nullptr;
    if (SUCCEEDED(CoCreateInstance(CLSID_TF_InputProcessorProfiles, nullptr, CLSCTX_INPROC_SERVER, IID_ITfInputProcessorProfileMgr, (void**)&profMgr)) && profMgr) {
        profMgr->UnregisterProfile(CLSID_MinimalIME, kLangId, GUID_Profile_MinimalIME, 0);
        profMgr->Release();
    }

    UnregisterComServer();
    if (needUninit) CoUninitialize();
    return S_OK;
}

STDAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, void** ppv) {
    if (!IsEqualCLSID(rclsid, CLSID_MinimalIME)) return CLASS_E_CLASSNOTAVAILABLE;
    MinimalClassFactory* f = new MinimalClassFactory();
    HRESULT hr = f->QueryInterface(riid, ppv);
    f->Release();
    return hr;
}

STDAPI DllCanUnloadNow() {
    return (g_dllRefCount.load() == 0) ? S_OK : S_FALSE;
}

BOOL APIENTRY DllMain(HMODULE hModule, DWORD ul_reason_for_call, LPVOID) {
    if (ul_reason_for_call == DLL_PROCESS_ATTACH) {
        g_hInst = hModule;
        DisableThreadLibraryCalls(hModule);
    }
    return TRUE;
}
