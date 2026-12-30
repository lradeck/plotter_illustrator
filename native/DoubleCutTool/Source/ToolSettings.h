#ifndef __TOOLSETTINGS_H__
#define __TOOLSETTINGS_H__

#include "PathEdit.h"

struct ToolSettings {
	double cutOverMm;
	bool connectLoops;
	double loopMm;
	double overlapMm;
	bool fadeIn;
	double curveOffsetMm;
	double curveSteepnessMm;
	double gapMinPt;
	double gapMaxPt;
	double dashPt;
	double solidPct;
	bool gapReverse;
	char peelFlat[64];
	char peelSide[64];
	char peelBridge[64];
	double peelSpeed;
	double peelOverlapMm;
};

ToolSettings LoadToolSettings();
void SaveToolSettings(const ToolSettings& settings);
ASErr ShowToolSettings(PathEditKind kind);

#endif
