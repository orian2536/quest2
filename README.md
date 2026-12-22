# The Trip Quest - הפתרון שלי

בניתי מערכת multi-agent אמיתית: סוכן נסיעות (אורקסטרטור - קוד Python דטרמיניסטי, לא קריאת LLM, כי תפקידו תזמור בלבד) שמנהל שלושה סוכני LLM מומחים (מסלול, תקציב, נגישות ואילוצים) בלולאת הצעה/פסילה/תיקון (עד 3 סבבים), עד להחלטת `feasible`/`infeasible` על כל אחד מ-4 התרחישים.

**כלי ומודל**: קריאות אמיתיות ל-CLI של Claude Code (`claude -p`, מצב headless) תחת מנוי Claude Code הקיים שלי - מודל Sonnet (`claude-sonnet-5-5`). בלי מפתח API נפרד ובלי עלות נוספת מעבר למנוי.

**איך מריצים**: מתוך `your_solution/yourProjectCode/src/` מריצים `python stage4_travel_agent.py` (כל 4 התרחישים, שומר ל-`your_solution/outputs/`), ולאימות `python instructions_and_data/selfValidationTool/validate.py` מהשורש. פרטים מלאים ב-`your_solution/yourProjectCode/README.md`.

**תוצאות**: s1, s2, s3 - `feasible` (אילת; בחלק מההרצות רק אחרי שאתונה נפסלה בפועל על ידי סוכן הנגישות בגלל דרכון יעל - איזו הרצה בדיוק דורשת תיקון משתנה בין הרצה להרצה, ראו `stage1-single-agent/failure-log.md`). s4 - `infeasible` אחרי 3 סבבים אמיתיים (אתונה נפסלת על דרכון ומדרגות, לונדון על תקציב), עם 3 חלופות מלאות, כל אחת עם `relaxes` שונה מתוך ארבעת האפשרויות (passport/budget/abroad_only/everyone_travels). כל 8 הקבצים ב-`your_solution/outputs/` עברו את `validate.py` הרשמי.

פירוט מלא לכל שלב: [שלב 1](your_solution/stage1-single-agent/) · [שלב 2](your_solution/stage2-team-design/) · [שלב 3](your_solution/stage3-agents/) · [שלב 4](your_solution/stage4-travel-agent/)

---

## זכויות יוצרים

כל החומרים בריפו זה הם קניינה של **Place IL**. אסור להעתיק או לעשות בהם שימוש מחוץ לאתגר ללא אישור מראש ובכתב מ-Place IL.

© Place IL
