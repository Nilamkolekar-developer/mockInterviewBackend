"""Business rules in one place. Change prices and limits here or in the plans table."""

# min_years: experience the interviewer must have. pay: rupees for one interview.
LEVELS = {
    "fresher": {"name": "Fresher", "min_years": 2, "minutes": 30, "pay": 150},
    "junior": {"name": "1 to 3 years", "min_years": 4, "minutes": 45, "pay": 300},
    "mid": {"name": "3 to 6 years", "min_years": 7, "minutes": 60, "pay": 600},
    "senior": {"name": "6+ years", "min_years": 10, "minutes": 60, "pay": 1000},
}

LANGUAGES = ["English", "Hindi", "Marathi"]

GAP_MINUTES = 15          # rest between two interviews
SLOT_DAYS = 7             # how many days ahead a candidate can choose
SLOT_NOTICE_HOURS = 6     # a new interview cannot start sooner than this
ANSWER_HOURS = 2          # time the interviewer has to accept
FREE_CANCEL_HOURS = 6     # cancel before this and the interview comes back
JOIN_BEFORE_MINUTES = 10  # when the video link opens
ABSENT_AFTER_MINUTES = 10  # wait this long before saying that the other person did not come
ABSENT_REPORT_HOURS = 24  # after the interview ends
WRONG_LOGINS = 5          # then the login waits
LOGIN_WAIT_MINUTES = 15

DEFAULT_POINTS = [
    "Subject knowledge",
    "Problem solving",
    "Communication",
    "Confidence",
    "Explaining your experience",
]


def result_text(total: int) -> str:
    """Practice result out of 25. It is never 'selected' or 'rejected'."""
    if total >= 21:
        return "Ready"
    if total >= 15:
        return "Almost ready"
    return "Needs more practice"