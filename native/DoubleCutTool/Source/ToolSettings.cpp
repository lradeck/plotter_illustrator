#include "IllustratorSDK.h"
#include "ToolSettings.h"
#include "DoubleCutToolSuites.h"
#include "resource.h"

#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace {

const char* kPref = "DoubleCutTool";
const char* kFile = "C:\\Users\\Leon\\Downloads\\doublecut\\tool-settings.json";

bool ReadNumber(const char* text, const char* key, double& value)
{
	const char* found = strstr(text, key);
	if (!found) return false;
	found += strlen(key);
	while (*found == '"' || *found == ' ' || *found == ':' || *found == '\t') ++found;
	char* end = NULL;
	double number = strtod(found, &end);
	if (end == found || number <= 0) return false;
	value = number;
	return true;
}

bool ReadSigned(const char* text, const char* key, double& value)
{
	const char* found = strstr(text, key);
	if (!found) return false;
	found += strlen(key);
	while (*found == '"' || *found == ' ' || *found == ':' || *found == '\t') ++found;
	char* end = NULL;
	double number = strtod(found, &end);
	if (end == found) return false;
	value = number;
	return true;
}

bool ReadText(const char* text, const char* key, char* out, size_t count)
{
	const char* found = strstr(text, key);
	if (!found || count < 2) return false;
	found += strlen(key);
	found = strchr(found, ':');
	if (!found) return false;
	found = strchr(found, '"');
	if (!found) return false;
	found++;
	size_t n = 0;
	while (found[n] && found[n] != '"' && n + 1 < count) {
		out[n] = found[n];
		n++;
	}
	out[n] = 0;
	return n > 0;
}

bool ReadFlag(const char* text, const char* key, bool& value)
{
	const char* found = strstr(text, key);
	if (!found) return false;
	found += strlen(key);
	while (*found == '"' || *found == ' ' || *found == ':' || *found == '\t') ++found;
	if (strncmp(found, "true", 4) == 0) {
		value = true;
		return true;
	}
	if (strncmp(found, "false", 5) == 0) {
		value = false;
		return true;
	}
	return false;
}

void LoadFile(ToolSettings& settings)
{
	HANDLE file = CreateFileA(kFile, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
	if (file == INVALID_HANDLE_VALUE) return;
	char text[2048];
	DWORD got = 0;
	BOOL ok = ReadFile(file, text, sizeof(text) - 1, &got, NULL);
	CloseHandle(file);
	if (!ok || got == 0) return;
	if (got >= sizeof(text)) got = sizeof(text) - 1;
	text[got] = 0;
	ReadNumber(text, "cutOverMm", settings.cutOverMm);
	ReadNumber(text, "loopMm", settings.loopMm);
	ReadNumber(text, "overlapMm", settings.overlapMm);
	ReadNumber(text, "curveOffsetMm", settings.curveOffsetMm);
	ReadSigned(text, "curveSteepnessMm", settings.curveSteepnessMm);
	ReadNumber(text, "gapMinPt", settings.gapMinPt);
	ReadNumber(text, "gapMaxPt", settings.gapMaxPt);
	ReadNumber(text, "dashPt", settings.dashPt);
	ReadSigned(text, "solidPct", settings.solidPct);
	ReadFlag(text, "connectLoops", settings.connectLoops);
	ReadFlag(text, "fadeIn", settings.fadeIn);
	ReadFlag(text, "gapReverse", settings.gapReverse);
	ReadText(text, "peelFlat", settings.peelFlat, sizeof(settings.peelFlat));
	ReadText(text, "peelSide", settings.peelSide, sizeof(settings.peelSide));
	ReadText(text, "peelBridge", settings.peelBridge, sizeof(settings.peelBridge));
	ReadNumber(text, "peelSpeed", settings.peelSpeed);
	ReadNumber(text, "peelOverlapMm", settings.peelOverlapMm);
}

void SaveFile(const ToolSettings& settings)
{
	char text[1600];
	sprintf_s(text,
		"{\n  \"cutOverMm\": %.4f,\n  \"connectLoops\": %s,\n  \"loopMm\": %.4f,\n  \"overlapMm\": %.4f,\n  \"fadeIn\": %s,\n  \"curveOffsetMm\": %.4f,\n  \"curveSteepnessMm\": %.4f,\n  \"gapMinPt\": %.4f,\n  \"gapMaxPt\": %.4f,\n  \"dashPt\": %.4f,\n  \"solidPct\": %.4f,\n  \"gapReverse\": %s,\n  \"peelFlat\": \"%s\",\n  \"peelSide\": \"%s\",\n  \"peelBridge\": \"%s\",\n  \"peelSpeed\": %.4f,\n  \"peelOverlapMm\": %.4f\n}\n",
		settings.cutOverMm,
		settings.connectLoops ? "true" : "false",
		settings.loopMm,
		settings.overlapMm,
		settings.fadeIn ? "true" : "false",
		settings.curveOffsetMm,
		settings.curveSteepnessMm,
		settings.gapMinPt,
		settings.gapMaxPt,
		settings.dashPt,
		settings.solidPct,
		settings.gapReverse ? "true" : "false",
		settings.peelFlat,
		settings.peelSide,
		settings.peelBridge,
		settings.peelSpeed,
		settings.peelOverlapMm);
	HANDLE file = CreateFileA(kFile, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
	if (file == INVALID_HANDLE_VALUE) return;
	DWORD wrote = 0;
	WriteFile(file, text, (DWORD)strlen(text), &wrote, NULL);
	CloseHandle(file);
}

HMODULE Module()
{
	HMODULE module = NULL;
	GetModuleHandleExA(
		GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
		(LPCSTR)&ShowToolSettings,
		&module);
	return module;
}

void FormatMm(double value, char* text, size_t count)
{
	sprintf_s(text, count, "%.2f", value);
	for (char* p = text; *p; ++p) if (*p == '.') *p = ',';
}

double ParseMm(const char* text, double fallback)
{
	char buf[64];
	buf[63] = 0;
	strncpy_s(buf, 64, text, _TRUNCATE);
	for (char* p = buf; *p; ++p) if (*p == ',') *p = '.';
	char* end = NULL;
	double value = strtod(buf, &end);
	if (end == buf || value <= 0) return fallback;
	return value;
}

double ParseSignedMm(const char* text, double fallback)
{
	char buf[64];
	buf[63] = 0;
	strncpy_s(buf, 64, text, _TRUNCATE);
	for (char* p = buf; *p; ++p) if (*p == ',') *p = '.';
	char* end = NULL;
	double value = strtod(buf, &end);
	if (end == buf) return fallback;
	return value;
}

void ReadBox(HWND dlg, int id, double& value)
{
	char text[64];
	GetDlgItemTextA(dlg, id, text, 64);
	value = ParseMm(text, value);
}

void ReadSignedBox(HWND dlg, int id, double& value)
{
	char text[64];
	GetDlgItemTextA(dlg, id, text, 64);
	value = ParseSignedMm(text, value);
}

INT_PTR CALLBACK CutProc(HWND dlg, UINT msg, WPARAM wp, LPARAM lp)
{
	ToolSettings* settings = (ToolSettings*)GetWindowLongPtr(dlg, GWLP_USERDATA);
	if (msg == WM_INITDIALOG) {
		settings = (ToolSettings*)lp;
		SetWindowLongPtr(dlg, GWLP_USERDATA, lp);
		char text[64];
		FormatMm(settings->cutOverMm, text, 64);
		SetDlgItemTextA(dlg, IDC_CUT_MM, text);
		FormatMm(settings->loopMm, text, 64);
		SetDlgItemTextA(dlg, IDC_LOOP_MM, text);
		CheckDlgButton(dlg, IDC_CONNECT, settings->connectLoops ? BST_CHECKED : BST_UNCHECKED);
		return TRUE;
	}
	if (msg == WM_COMMAND && settings) {
		int id = LOWORD(wp);
		int code = HIWORD(wp);
		if (id == IDC_CUT_MM && code == EN_CHANGE) {
			ReadBox(dlg, IDC_CUT_MM, settings->cutOverMm);
			SaveToolSettings(*settings);
			return TRUE;
		}
		if (id == IDC_LOOP_MM && code == EN_CHANGE) {
			ReadBox(dlg, IDC_LOOP_MM, settings->loopMm);
			SaveToolSettings(*settings);
			return TRUE;
		}
		if (id == IDC_CONNECT && code == BN_CLICKED) {
			settings->connectLoops = IsDlgButtonChecked(dlg, IDC_CONNECT) == BST_CHECKED;
			SaveToolSettings(*settings);
			return TRUE;
		}
		if (id == IDOK) {
			ReadBox(dlg, IDC_CUT_MM, settings->cutOverMm);
			ReadBox(dlg, IDC_LOOP_MM, settings->loopMm);
			settings->connectLoops = IsDlgButtonChecked(dlg, IDC_CONNECT) == BST_CHECKED;
			SaveToolSettings(*settings);
			EndDialog(dlg, IDOK);
			return TRUE;
		}
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDCANCEL) {
		EndDialog(dlg, IDCANCEL);
		return TRUE;
	}
	return FALSE;
}

INT_PTR CALLBACK SplitProc(HWND dlg, UINT msg, WPARAM wp, LPARAM)
{
	if (msg == WM_INITDIALOG) return TRUE;
	if (msg == WM_COMMAND && (LOWORD(wp) == IDOK || LOWORD(wp) == IDCANCEL)) {
		EndDialog(dlg, LOWORD(wp));
		return TRUE;
	}
	return FALSE;
}

INT_PTR CALLBACK OverlapProc(HWND dlg, UINT msg, WPARAM wp, LPARAM lp)
{
	ToolSettings* settings = (ToolSettings*)GetWindowLongPtr(dlg, GWLP_USERDATA);
	if (msg == WM_INITDIALOG) {
		settings = (ToolSettings*)lp;
		SetWindowLongPtr(dlg, GWLP_USERDATA, lp);
		char text[64];
		FormatMm(settings->overlapMm, text, 64);
		SetDlgItemTextA(dlg, IDC_OVERLAP_MM, text);
		FormatMm(settings->curveOffsetMm, text, 64);
		SetDlgItemTextA(dlg, IDC_CURVE_OFFSET_MM, text);
		FormatMm(settings->curveSteepnessMm, text, 64);
		SetDlgItemTextA(dlg, IDC_CURVE_STEEP_MM, text);
		CheckDlgButton(dlg, IDC_FADE_IN, settings->fadeIn ? BST_CHECKED : BST_UNCHECKED);
		return TRUE;
	}
	if (msg == WM_COMMAND && settings && HIWORD(wp) == EN_CHANGE) {
		if (LOWORD(wp) == IDC_OVERLAP_MM) ReadBox(dlg, IDC_OVERLAP_MM, settings->overlapMm);
		else if (LOWORD(wp) == IDC_CURVE_OFFSET_MM) ReadBox(dlg, IDC_CURVE_OFFSET_MM, settings->curveOffsetMm);
		else if (LOWORD(wp) == IDC_CURVE_STEEP_MM) ReadSignedBox(dlg, IDC_CURVE_STEEP_MM, settings->curveSteepnessMm);
		else return FALSE;
		SaveToolSettings(*settings);
		return TRUE;
	}
	if (msg == WM_COMMAND && settings && LOWORD(wp) == IDC_FADE_IN && HIWORD(wp) == BN_CLICKED) {
		settings->fadeIn = IsDlgButtonChecked(dlg, IDC_FADE_IN) == BST_CHECKED;
		SaveToolSettings(*settings);
		return TRUE;
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDOK && settings) {
		ReadBox(dlg, IDC_OVERLAP_MM, settings->overlapMm);
		ReadBox(dlg, IDC_CURVE_OFFSET_MM, settings->curveOffsetMm);
		ReadSignedBox(dlg, IDC_CURVE_STEEP_MM, settings->curveSteepnessMm);
		settings->fadeIn = IsDlgButtonChecked(dlg, IDC_FADE_IN) == BST_CHECKED;
		SaveToolSettings(*settings);
		EndDialog(dlg, IDOK);
		return TRUE;
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDCANCEL) {
		EndDialog(dlg, IDCANCEL);
		return TRUE;
	}
	return FALSE;
}

void ReadGapBox(HWND dlg, int id, double& value, bool allowZero)
{
	char text[64];
	GetDlgItemTextA(dlg, id, text, 64);
	char buf[64];
	buf[63] = 0;
	strncpy_s(buf, 64, text, _TRUNCATE);
	for (char* p = buf; *p; ++p) if (*p == ',') *p = '.';
	char* end = NULL;
	double parsed = strtod(buf, &end);
	if (end == buf) return;
	if (!allowZero && parsed <= 0) return;
	if (allowZero && parsed < 0) return;
	value = parsed;
}

INT_PTR CALLBACK GapProc(HWND dlg, UINT msg, WPARAM wp, LPARAM lp)
{
	ToolSettings* settings = (ToolSettings*)GetWindowLongPtr(dlg, GWLP_USERDATA);
	if (msg == WM_INITDIALOG) {
		settings = (ToolSettings*)lp;
		SetWindowLongPtr(dlg, GWLP_USERDATA, lp);
		char text[64];
		FormatMm(settings->gapMinPt, text, 64);
		SetDlgItemTextA(dlg, IDC_GAP_MIN, text);
		FormatMm(settings->gapMaxPt, text, 64);
		SetDlgItemTextA(dlg, IDC_GAP_MAX, text);
		FormatMm(settings->dashPt, text, 64);
		SetDlgItemTextA(dlg, IDC_DASH_PT, text);
		FormatMm(settings->solidPct, text, 64);
		SetDlgItemTextA(dlg, IDC_SOLID_PCT, text);
		CheckDlgButton(dlg, IDC_GAP_REVERSE, settings->gapReverse ? BST_CHECKED : BST_UNCHECKED);
		return TRUE;
	}
	if (msg == WM_COMMAND && settings && LOWORD(wp) == IDC_GAP_REVERSE && HIWORD(wp) == BN_CLICKED) {
		settings->gapReverse = IsDlgButtonChecked(dlg, IDC_GAP_REVERSE) == BST_CHECKED;
		SaveToolSettings(*settings);
		return TRUE;
	}
	if (msg == WM_COMMAND && settings && HIWORD(wp) == EN_CHANGE) {
		if (LOWORD(wp) == IDC_GAP_MIN) ReadGapBox(dlg, IDC_GAP_MIN, settings->gapMinPt, false);
		else if (LOWORD(wp) == IDC_GAP_MAX) ReadGapBox(dlg, IDC_GAP_MAX, settings->gapMaxPt, false);
		else if (LOWORD(wp) == IDC_DASH_PT) ReadGapBox(dlg, IDC_DASH_PT, settings->dashPt, false);
		else if (LOWORD(wp) == IDC_SOLID_PCT) ReadGapBox(dlg, IDC_SOLID_PCT, settings->solidPct, true);
		else return FALSE;
		if (settings->solidPct > 100) settings->solidPct = 100;
		SaveToolSettings(*settings);
		return TRUE;
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDOK && settings) {
		ReadGapBox(dlg, IDC_GAP_MIN, settings->gapMinPt, false);
		ReadGapBox(dlg, IDC_GAP_MAX, settings->gapMaxPt, false);
		ReadGapBox(dlg, IDC_DASH_PT, settings->dashPt, false);
		ReadGapBox(dlg, IDC_SOLID_PCT, settings->solidPct, true);
		settings->gapReverse = IsDlgButtonChecked(dlg, IDC_GAP_REVERSE) == BST_CHECKED;
		if (settings->solidPct > 100) settings->solidPct = 100;
		if (settings->gapMaxPt < settings->gapMinPt) {
			double swap = settings->gapMinPt;
			settings->gapMinPt = settings->gapMaxPt;
			settings->gapMaxPt = swap;
		}
		SaveToolSettings(*settings);
		EndDialog(dlg, IDOK);
		return TRUE;
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDCANCEL) {
		EndDialog(dlg, IDCANCEL);
		return TRUE;
	}
	return FALSE;
}

void ReadRecipeBox(HWND dlg, int id, char* out, size_t count)
{
	char text[64];
	GetDlgItemTextA(dlg, id, text, 64);
	if (!text[0]) return;
	strncpy_s(out, count, text, _TRUNCATE);
}

INT_PTR CALLBACK PeelProc(HWND dlg, UINT msg, WPARAM wp, LPARAM lp)
{
	ToolSettings* settings = (ToolSettings*)GetWindowLongPtr(dlg, GWLP_USERDATA);
	if (msg == WM_INITDIALOG) {
		settings = (ToolSettings*)lp;
		SetWindowLongPtr(dlg, GWLP_USERDATA, lp);
		SetDlgItemTextA(dlg, IDC_PEEL_FLAT, settings->peelFlat);
		SetDlgItemTextA(dlg, IDC_PEEL_SIDE, settings->peelSide);
		char text[64];
		FormatMm(settings->peelSpeed, text, 64);
		SetDlgItemTextA(dlg, IDC_PEEL_SPEED, text);
		FormatMm(settings->peelOverlapMm, text, 64);
		SetDlgItemTextA(dlg, IDC_PEEL_OVER, text);
		return TRUE;
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDOK && settings) {
		ReadRecipeBox(dlg, IDC_PEEL_FLAT, settings->peelFlat, sizeof(settings->peelFlat));
		ReadRecipeBox(dlg, IDC_PEEL_SIDE, settings->peelSide, sizeof(settings->peelSide));
		ReadGapBox(dlg, IDC_PEEL_SPEED, settings->peelSpeed, false);
		ReadGapBox(dlg, IDC_PEEL_OVER, settings->peelOverlapMm, false);
		SaveToolSettings(*settings);
		EndDialog(dlg, IDOK);
		return TRUE;
	}
	if (msg == WM_COMMAND && LOWORD(wp) == IDCANCEL) {
		EndDialog(dlg, IDCANCEL);
		return TRUE;
	}
	return FALSE;
}

} // namespace

ToolSettings LoadToolSettings()
{
	ToolSettings settings;
	settings.cutOverMm = 0.5;
	settings.connectLoops = false;
	settings.loopMm = 2.0;
	settings.overlapMm = 0.5;
	settings.fadeIn = false;
	settings.curveOffsetMm = 1.0;
	settings.curveSteepnessMm = 0.5;
	settings.gapMinPt = 1.5;
	settings.gapMaxPt = 1.9;
	settings.dashPt = 10.0;
	settings.solidPct = 0.0;
	settings.gapReverse = false;
	strcpy_s(settings.peelFlat, "13-8-10-10-10-10");
	strcpy_s(settings.peelSide, "13-8-11-11-11");
	strcpy_s(settings.peelBridge, "13-8-10-10-10-10");
	settings.peelSpeed = 2.0;
	settings.peelOverlapMm = 2.0;
	double value = 0;
	if (sAIPreference->GetRealPreference(kPref, "cutOverMm", &value) == kNoErr && value > 0) settings.cutOverMm = value;
	if (sAIPreference->GetRealPreference(kPref, "loopMm", &value) == kNoErr && value > 0) settings.loopMm = value;
	if (sAIPreference->GetRealPreference(kPref, "overlapMm", &value) == kNoErr && value > 0) settings.overlapMm = value;
	if (sAIPreference->GetRealPreference(kPref, "curveOffsetMm", &value) == kNoErr && value > 0) settings.curveOffsetMm = value;
	if (sAIPreference->GetRealPreference(kPref, "curveSteepnessMm", &value) == kNoErr) settings.curveSteepnessMm = value;
	if (sAIPreference->GetRealPreference(kPref, "gapMinPt", &value) == kNoErr && value > 0) settings.gapMinPt = value;
	if (sAIPreference->GetRealPreference(kPref, "gapMaxPt", &value) == kNoErr && value > 0) settings.gapMaxPt = value;
	if (sAIPreference->GetRealPreference(kPref, "dashPt", &value) == kNoErr && value > 0) settings.dashPt = value;
	if (sAIPreference->GetRealPreference(kPref, "solidPct", &value) == kNoErr && value >= 0) settings.solidPct = value;
	if (sAIPreference->GetRealPreference(kPref, "peelSpeed", &value) == kNoErr && value > 0) settings.peelSpeed = value;
	if (sAIPreference->GetRealPreference(kPref, "peelOverlapMm", &value) == kNoErr && value > 0) settings.peelOverlapMm = value;
	AIBoolean flag = false;
	if (sAIPreference->GetBooleanPreference(kPref, "connectLoops", &flag) == kNoErr) settings.connectLoops = flag != false;
	if (sAIPreference->GetBooleanPreference(kPref, "fadeIn", &flag) == kNoErr) settings.fadeIn = flag != false;
	if (sAIPreference->GetBooleanPreference(kPref, "gapReverse", &flag) == kNoErr) settings.gapReverse = flag != false;
	LoadFile(settings);
	if (!strpbrk(settings.peelFlat, "0123456789")) strcpy_s(settings.peelFlat, "13-8-10-10-10-10");
	if (!strpbrk(settings.peelSide, "0123456789")) strcpy_s(settings.peelSide, "13-8-11-11-11");
	if (settings.solidPct < 0) settings.solidPct = 0;
	if (settings.solidPct > 100) settings.solidPct = 100;
	if (settings.gapMaxPt < settings.gapMinPt) {
		double swap = settings.gapMinPt;
		settings.gapMinPt = settings.gapMaxPt;
		settings.gapMaxPt = swap;
	}
	return settings;
}

void SaveToolSettings(const ToolSettings& settings)
{
	SaveFile(settings);
	sAIPreference->PutRealPreference(kPref, "cutOverMm", settings.cutOverMm);
	sAIPreference->PutRealPreference(kPref, "loopMm", settings.loopMm);
	sAIPreference->PutRealPreference(kPref, "overlapMm", settings.overlapMm);
	sAIPreference->PutRealPreference(kPref, "curveOffsetMm", settings.curveOffsetMm);
	sAIPreference->PutRealPreference(kPref, "curveSteepnessMm", settings.curveSteepnessMm);
	sAIPreference->PutRealPreference(kPref, "gapMinPt", settings.gapMinPt);
	sAIPreference->PutRealPreference(kPref, "gapMaxPt", settings.gapMaxPt);
	sAIPreference->PutRealPreference(kPref, "dashPt", settings.dashPt);
	sAIPreference->PutRealPreference(kPref, "solidPct", settings.solidPct);
	sAIPreference->PutBooleanPreference(kPref, "connectLoops", settings.connectLoops ? true : false);
	sAIPreference->PutBooleanPreference(kPref, "fadeIn", settings.fadeIn ? true : false);
	sAIPreference->PutBooleanPreference(kPref, "gapReverse", settings.gapReverse ? true : false);
	sAIPreference->PutRealPreference(kPref, "peelSpeed", settings.peelSpeed);
	sAIPreference->PutRealPreference(kPref, "peelOverlapMm", settings.peelOverlapMm);
}

ASErr EditToolOptions(PathEditKind kind)
{
	return ShowToolSettings(kind);
}

ASErr ShowToolSettings(PathEditKind kind)
{
	ToolSettings settings = LoadToolSettings();
	INT_PTR result = IDCANCEL;
	if (kind == kEditCutOver) result = DialogBoxParam(Module(), MAKEINTRESOURCE(IDD_CUTOVER), GetActiveWindow(), CutProc, (LPARAM)&settings);
	else if (kind == kEditSplitInward) result = DialogBoxParam(Module(), MAKEINTRESOURCE(IDD_SPLIT), GetActiveWindow(), SplitProc, 0);
	else if (kind == kEditGapDash) result = DialogBoxParam(Module(), MAKEINTRESOURCE(IDD_GAPDASH), GetActiveWindow(), GapProc, (LPARAM)&settings);
	else if (kind == kEditPeel) result = DialogBoxParam(Module(), MAKEINTRESOURCE(IDD_PEEL), GetActiveWindow(), PeelProc, (LPARAM)&settings);
	else result = DialogBoxParam(Module(), MAKEINTRESOURCE(IDD_OVERLAP), GetActiveWindow(), OverlapProc, (LPARAM)&settings);
	if (result == IDOK) SaveToolSettings(settings);
	return kNoErr;
}
