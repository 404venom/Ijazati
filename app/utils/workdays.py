from datetime import date, timedelta

def get_workdays(start_date: date, end_date: date) -> int:
    """Calcule le nombre de jours ouvrés (lundi au jeudi) entre deux dates incluses."""
    total_days = (end_date - start_date).days + 1
    workdays = 0
    for i in range(total_days):
        current = start_date + timedelta(days=i)
        # Exclure vendredi (4) et samedi (5)
        if current.weekday() not in [4, 5]:
            workdays += 1
    return workdays