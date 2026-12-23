#define UNICODE
#define _UNICODE
#define COBJMACROS
#include <windows.h>
#include <shobjidl.h>
#include <stdio.h>

#define TITLE L"Local Video Pixelator"

static HRESULT write_text(const WCHAR *text) {
    DWORD written, bytes = (DWORD)(wcslen(text) * sizeof(WCHAR));
    return WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), text, bytes, &written, NULL)
        && bytes == written ? S_OK : E_FAIL;
}

// Writes the path of each chosen video, one on each line.
static int pick_videos(void) {
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return 1;
    IFileOpenDialog *dialog = NULL;
    HRESULT result = CoCreateInstance(&CLSID_FileOpenDialog, NULL, CLSCTX_INPROC_SERVER,
                                      &IID_IFileOpenDialog, (void **)&dialog);
    if (SUCCEEDED(result)) {
        IFileOpenDialog_SetTitle(dialog, L"Choose one or more videos");
        const COMDLG_FILTERSPEC videos = { L"Videos (*.mp4, *.mov)", L"*.mp4;*.mov" };
        result = IFileOpenDialog_SetFileTypes(dialog, 1, &videos);
        if (SUCCEEDED(result))
            result = IFileOpenDialog_SetOptions(dialog, FOS_FILEMUSTEXIST | FOS_FORCEFILESYSTEM |
                                            FOS_PATHMUSTEXIST | FOS_DONTADDTORECENT |
                                            FOS_ALLOWMULTISELECT);
        if (SUCCEEDED(result)) result = IFileOpenDialog_Show(dialog, NULL);
        IShellItemArray *items = NULL;
        DWORD count = 0;
        if (SUCCEEDED(result)) result = IFileOpenDialog_GetResults(dialog, &items);
        if (SUCCEEDED(result)) result = IShellItemArray_GetCount(items, &count);
        for (DWORD i = 0; SUCCEEDED(result) && i < count; i++) {
            IShellItem *item = NULL;
            PWSTR path = NULL;
            result = IShellItemArray_GetItemAt(items, i, &item);
            if (SUCCEEDED(result)) result = IShellItem_GetDisplayName(item, SIGDN_FILESYSPATH, &path);
            if (SUCCEEDED(result)) result = write_text(path);
            if (SUCCEEDED(result)) result = write_text(L"\n");
            CoTaskMemFree(path);
            if (item) IShellItem_Release(item);
        }
        if (items) IShellItemArray_Release(items);
        IFileOpenDialog_Release(dialog);
    }
    CoUninitialize();
    return FAILED(result) && result != HRESULT_FROM_WIN32(ERROR_CANCELLED);
}

int WINAPI WinMain(HINSTANCE instance, HINSTANCE prev, LPSTR args, int show) {
    if (!strcmp(args, "--pick")) return pick_videos();
    WCHAR dir[32768], exe[32768], cmd[32768];
    DWORD size = GetModuleFileNameW(NULL, dir, 32768);
    if (!size || size >= 32700) {
        MessageBoxW(NULL, L"Move the entire Pixelator folder to a shorter path and try again.",
                    TITLE, MB_ICONERROR);
        return 1;
    }
    *wcsrchr(dir, L'\\') = 0;
    swprintf(exe, 32768, L"%ls\\runtime\\python.exe", dir);

    HWND splash = CreateWindowW(L"STATIC", L"Starting Local Video Pixelator…",
        WS_POPUP | WS_BORDER | SS_CENTER | SS_CENTERIMAGE,
        (GetSystemMetrics(SM_CXSCREEN)-360)/2, (GetSystemMetrics(SM_CYSCREEN)-80)/2,
        360, 80, NULL, NULL, instance, NULL);
    ShowWindow(splash, SW_SHOW);
    UpdateWindow(splash);
    swprintf(cmd, 32768, L"\"%ls\" -I -B portable.py %llu", exe, (unsigned long long)splash);
    STARTUPINFOW start = { .cb = sizeof(start) };
    PROCESS_INFORMATION process;
    if (!CreateProcessW(exe, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                        NULL, dir, &start, &process)) {
        DestroyWindow(splash);
        MessageBoxW(NULL, L"Pixelator could not start. Extract the entire ZIP into a new folder and open the app there.",
                    TITLE, MB_ICONERROR);
        return 1;
    }
    CloseHandle(process.hThread);
    while (IsWindow(splash)) {
        DWORD state = MsgWaitForMultipleObjects(1, &process.hProcess, FALSE, 30000, QS_ALLINPUT);
        if (state != WAIT_OBJECT_0 + 1) break;
        MSG msg;
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
    }
    CloseHandle(process.hProcess);
    return 0;
}
