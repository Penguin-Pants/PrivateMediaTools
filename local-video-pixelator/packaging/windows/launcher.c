#define UNICODE
#define _UNICODE
#define COBJMACROS
#include <windows.h>
#include <shobjidl.h>
#include <stdio.h>

#define TITLE L"Local Video Pixelator"

static int pick_video(void) {
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return 1;
    IFileOpenDialog *dialog = NULL;
    HRESULT result = CoCreateInstance(&CLSID_FileOpenDialog, NULL, CLSCTX_INPROC_SERVER,
                                      &IID_IFileOpenDialog, (void **)&dialog);
    if (SUCCEEDED(result)) {
        IFileOpenDialog_SetTitle(dialog, L"Choose one video");
        const COMDLG_FILTERSPEC videos = { L"Videos (*.mp4, *.mov)", L"*.mp4;*.mov" };
        result = IFileOpenDialog_SetFileTypes(dialog, 1, &videos);
        if (SUCCEEDED(result))
            result = IFileOpenDialog_SetOptions(dialog, FOS_FILEMUSTEXIST | FOS_FORCEFILESYSTEM |
                                            FOS_PATHMUSTEXIST | FOS_DONTADDTORECENT);
        if (SUCCEEDED(result)) result = IFileOpenDialog_Show(dialog, NULL);
        IShellItem *item = NULL;
        if (SUCCEEDED(result)) result = IFileOpenDialog_GetResult(dialog, &item);
        if (SUCCEEDED(result)) {
            PWSTR path = NULL;
            result = IShellItem_GetDisplayName(item, SIGDN_FILESYSPATH, &path);
            if (SUCCEEDED(result)) {
                DWORD written;
                DWORD bytes = (DWORD)(wcslen(path) * sizeof(WCHAR));
                if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), path, bytes, &written, NULL)
                    || bytes != written) result = E_FAIL;
                CoTaskMemFree(path);
            }
            IShellItem_Release(item);
        }
        IFileOpenDialog_Release(dialog);
    }
    CoUninitialize();
    return FAILED(result) && result != HRESULT_FROM_WIN32(ERROR_CANCELLED);
}

int WINAPI WinMain(HINSTANCE instance, HINSTANCE prev, LPSTR args, int show) {
    if (!strcmp(args, "--pick")) return pick_video();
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
