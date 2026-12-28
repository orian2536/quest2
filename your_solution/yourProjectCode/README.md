# קוד הפרויקט

כל הסוכנים מיושמים כקריאות אמיתיות ל-CLI של Claude Code (`claude -p`, מצב headless), תחת ההתחברות הקיימת (המנוי) - **בלי שום מפתח API חיצוני**. ראו `src/llm.py` לפרטי העטיפה סביב ה-CLI.

## איך מריצים
1. ודאו ש-Claude Code מותקן ומחובר (מספיק `claude --version` לעבוד בטרמינל; אם לא, הגדירו `CLAUDE_EXE` לנתיב המלא ל-`claude.exe`, ראו `.env.example`).
2. דרישות: Python 3.8+ בלבד, בלי התקנות נוספות (כל התלויות הן ספריית התקן של Python).
3. הריצו מתוך `src/`: `python stage1_single_agent.py` (שלב 1, סוכן בודד), `python stage3_agents.py` (שלב 3, בדיקת כל סוכן מומחה בנפרד), או `python stage4_travel_agent.py` (שלב 4, האורקסטרטור המלא על 4 התרחישים - אפשר גם תרחיש בודד: `python stage4_travel_agent.py s4`).
4. הפלט הסופי של שלב 4 נשמר ב-`../outputs/trip_plan_s*.json` ו-`../outputs/trace_s*.json`. לאימות: `python ../../instructions_and_data/selfValidationTool/validate.py` מתיקיית השורש של הריפו.

## קבצים
- `src/llm.py` - עטיפה סביב ה-CLI של Claude Code (קריאה חד-פעמית, headless, `--tools ""` - בלי אף כלי מובנה - ומריצה מתיקייה זמנית ריקה, לא מהריפו).
- `src/world.py` - טעינת התרחישים וחבילת הנתונים (`instructions_and_data/`).
- `src/agents.py` - קריאה לשלושת הסוכנים המומחים; שואב את הפרומפטים ישירות מ-`stage3-agents/*/agent.md`.
- `src/floor.py` - בדיקה דטרמיניסטית (בלי LLM), לפני כל הצעה: חסימות (דרכון/`abroad_only`) ורצפת מחיר לכל יעד.
- `src/checks.py` - בדיקה דטרמיניסטית (בלי LLM), אחרי כל סבב: כל האילוצים הקשיחים, גם אם הסוכנים אישרו.
- `src/stage1_single_agent.py` - שלב 1 (סוכן בודד, עם גישה מלאה לתרחיש **וגם** לחבילת הנתונים - ראו `stage1-single-agent/prompt.md`).
- `src/stage3_agents.py` - שלב 3 (בדיקת כל סוכן מומחה בנפרד).
- `src/stage4_travel_agent.py` - שלב 4 (האורקסטרטור: `floor.py` לפני הלולאה, `checks.py` אחרי כל סבב, veto/revise, feasible/infeasible, בניית חלופות מוכחות).
- `src/tests/` - בדיקות יחידה דטרמיניסטיות (`unittest`, בלי קריאת LLM) ל-`floor.py` ו-`checks.py`: `python -m unittest discover -s tests` מתוך `src/`.
