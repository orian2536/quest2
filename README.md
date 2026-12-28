# The Trip Quest - הפתרון שלי

בניתי מערכת multi-agent אמיתית: סוכן נסיעות (אורקסטרטור - קוד Python דטרמיניסטי, לא קריאת LLM, כי תפקידו תזמור ואימות בלבד) שמנהל שלושה סוכני LLM מומחים (מסלול, תקציב, נגישות ואילוצים) בלולאת הצעה/פסילה/תיקון (עד 3 סבבים), לצד שני מודולים דטרמיניסטיים משלו - `floor.py` (חסימות ורצפת מחיר לכל יעד, **לפני** כל הצעה) ו-`checks.py` (כל האילוץ הקשיח, מחושב מחדש **אחרי** כל סבב, ווטו גם אם הסוכנים אישרו) - עד להחלטת `feasible`/`infeasible` על כל אחד מ-4 התרחישים.

**כלי ומודל**: קריאות אמיתיות ל-CLI של Claude Code (`claude -p`, מצב headless, `--tools ""` ומתיקייה זמנית ריקה) תחת מנוי Claude Code הקיים שלי - מודל Sonnet. בלי מפתח API נפרד ובלי עלות נוספת מעבר למנוי.

**איך מריצים**: מתוך `your_solution/yourProjectCode/src/` מריצים `python stage4_travel_agent.py` (כל 4 התרחישים, שומר ל-`your_solution/outputs/`), ולאימות `python instructions_and_data/selfValidationTool/validate.py` מהשורש. פרטים מלאים ב-`your_solution/yourProjectCode/README.md`.

**תוצאות**: s1, s2, s3 - `feasible` (אתונה חסומה בהוכחה דטרמיניסטית - דרכון יעל - עוד לפני כל הצעה; היעד הנבחר בפועל בין ETH ל-LON משתנה בין הרצות, שניהם תקינים). s4 - `infeasible` **בהוכחה**, לא רק כי 3 סבבים נגמרו: `floor.py` מוכיח ששלושת היעדים חסומים בשלוש דרכים בלתי-תלויות (ETH: `abroad_only`; ATH: דרכון יעל; LON: רצפת מחיר 21,305 ₪ מעל תקציב 17,000 ₪ - ראו טבלת ההוכחה ב-`stage4-travel-agent/rules.md`), עם 3 חלופות מלאות ומאומתות, כל אחת "מרפה" אילוץ אחר (`abroad_only`/`passport`/`budget`). כל 8 הקבצים ב-`your_solution/outputs/` עברו את `validate.py` הרשמי.

פירוט מלא לכל שלב: [שלב 1](your_solution/stage1-single-agent/) · [שלב 2](your_solution/stage2-team-design/) · [שלב 3](your_solution/stage3-agents/) · [שלב 4](your_solution/stage4-travel-agent/)

---

## זכויות יוצרים

כל החומרים בריפו זה הם קניינה של **Place IL**. אסור להעתיק או לעשות בהם שימוש מחוץ לאתגר ללא אישור מראש ובכתב מ-Place IL.

© Place IL
