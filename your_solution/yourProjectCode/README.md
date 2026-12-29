# קוד הפרויקט

כל הסוכנים מיושמים כקריאות אמיתיות ל-CLI של Claude Code (`claude -p`, מצב headless), תחת ההתחברות הקיימת (המנוי) - **בלי שום מפתח API חיצוני**. ראו `src/llm.py` לפרטי העטיפה סביב ה-CLI.

## איך מריצים
1. ודאו ש-Claude Code מותקן ומחובר (מספיק `claude --version` לעבוד בטרמינל; אם לא, הגדירו `CLAUDE_EXE` לנתיב המלא ל-`claude.exe`, ראו `.env.example`; הקוד לא טוען קובץ `.env`, צריך להגדיר את משתנה הסביבה בטרמינל).
2. דרישות: Python 3.8+ בלבד, בלי התקנות נוספות (כל התלויות הן ספריית התקן של Python).
3. הריצו מתוך `src/`: `python stage1_single_agent.py` (שלב 1, סוכן בודד), `python stage3_agents.py` (שלב 3, בדיקת כל סוכן מומחה בנפרד), או `python stage4_travel_agent.py` (שלב 4, האורקסטרטור המלא על 4 התרחישים - אפשר גם תרחיש בודד: `python stage4_travel_agent.py s4`).
4. הפלט הסופי של שלב 4 נשמר ב-`../outputs/trip_plan_s*.json` ו-`../outputs/trace_s*.json`. לאימות, **מתיקיית השורש של הריפו** (לא מ-`src/`): `python instructions_and_data/selfValidationTool/validate.py`.
   **ב-Windows**: אם הפלט בטרמינל (PowerShell) יוצא שבור/עם שגיאת קידוד, הגדירו UTF-8 למשתנה הסביבה לפני ההרצה (לא נוגעים ב-`validate.py` עצמו), עדיין מתיקיית השורש של הריפו:
   ```powershell
   $env:PYTHONIOENCODING = "utf-8"
   python instructions_and_data\selfValidationTool\validate.py
   ```
5. בדיקות יחידה (דטרמיניסטיות, בלי LLM, בלי עלות): מתוך `src/`, `python -m unittest discover -s tests`. **אין צורך ב-`pytest`** - כל הבדיקות כתובות עם `unittest` המובנה בפייתון; מי שכבר מותקן אצלו `pytest` יכול גם `python -m pytest tests/` (אותן בדיקות בדיוק, רק ראנר אחר).

## קבצים
- `src/llm.py` - עטיפה סביב ה-CLI של Claude Code (קריאה חד-פעמית, headless, `--tools ""` - בלי אף כלי מובנה - ומריצה מתיקייה זמנית ריקה, לא מהריפו).
- `src/world.py` - טעינת התרחישים וחבילת הנתונים (`instructions_and_data/`).
- `src/agents.py` - קריאה לשלושת הסוכנים המומחים; שואב את הפרומפטים ישירות מ-`stage3-agents/*/agent.md`.
- `src/floor.py` - בדיקה דטרמיניסטית (בלי LLM), לפני כל הצעה: חסימות (דרכון/`abroad_only`) ורצפת מחיר לכל יעד.
- `src/checks.py` - בדיקה דטרמיניסטית (בלי LLM), אחרי כל סבב: כל האילוצים הקשיחים, גם אם הסוכנים אישרו.
- `src/stage1_single_agent.py` - שלב 1 (סוכן בודד, עם גישה מלאה לתרחיש **וגם** לחבילת הנתונים - ראו `stage1-single-agent/prompt.md`).
- `src/stage3_agents.py` - שלב 3 (בדיקת כל סוכן מומחה בנפרד).
- `src/stage4_travel_agent.py` - שלב 4 (האורקסטרטור: `floor.py` לפני הלולאה, `checks.py` אחרי כל סבב, veto/revise, feasible/infeasible, בניית חלופות אמיתיות ליעדים שלא נשללו מראש).
- `src/tests/` - בדיקות יחידה דטרמיניסטיות (`unittest`, בלי קריאת LLM) ל-`floor.py`, `checks.py`, ולולאת הסבבים עצמה (`test_round_loop.py` - תשובות סוכנים מדומות, מסומנות בבירור כבדיקה, לא קריאת LLM אמיתית): `python -m unittest discover -s tests` מתוך `src/`.
- `evidence/` - `trace_s2.json` אמיתי מהיסטוריית git עם וטו אמיתי (לא מדומה), מריצה ישנה לפני ש-`floor.py` נבנה. ראו `evidence/README.md`.
- `viewer.html` - צופה HTML עצמאי (בלי שרת, בלי ספריות חיצוניות) להרצות: שיחת הסוכנים צעד-צעד סביב סוכן הנסיעות, ותוצאה סופית לכל תרחיש. נבנה על ידי `build_viewer.py` מתוך `../outputs/` ו-`evidence/`; להפקה מחדש: `python build_viewer.py` מתוך התיקייה הזו.
