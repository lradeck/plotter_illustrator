#ifndef __PATHEDIT_H__
#define __PATHEDIT_H__

#include "IllustratorSDK.h"

enum PathEditKind {
	kEditCutOver = 0,
	kEditSplitInward = 1,
	kEditOverlap = 2,
	kEditGapDash = 3,
	kEditPeel = 4
};

// Click is in artwork coordinates. A miss leaves the document unchanged.
ASErr EditPathAt(PathEditKind kind, const AIRealPoint& cursor, const AIEvent* event);

// Splits the clicked line into dashes. The gap is smallest at the center and grows toward the ends.
ASErr ApplyGapDash(const AIRealPoint& cursor, const AIEvent* event);

// Splits the clicked line by direction and names each segment with its cut recipe.
ASErr ApplyPeelLine(const AIRealPoint& cursor, const AIEvent* event);

// 2 when the click will use an existing anchor, 1 when it will add one on the path, 0 otherwise.
int CursorMode(const AIRealPoint& cursor);

// Same as CursorMode. While fade-in is waiting for the side click, returns 1 off the path.
int OverlapCursorMode(const AIRealPoint& cursor);

// Second click of fade-in: hold and drag. Along-path distance sets curve offset, off-path distance sets steepness.
ASErr DragFadePreview(const AIRealPoint& cursor);
ASErr FinishFadePreview(const AIRealPoint& cursor);

ASErr EditToolOptions(PathEditKind kind);

// Reverses every selected path. Does nothing when no path is selected.
ASErr ReverseSelectedPaths();

// Reverses only the path under the cursor, the way Direct Selection targets one path.
ASErr ReverseClickedPath(const AIRealPoint& cursor, const AIEvent* event);

#endif
