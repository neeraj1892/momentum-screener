import re

def is_numeric(s):
    try:
        float(str(s).replace(",", "").replace("%", "").replace("$", "").replace("₹", "").strip())
        return True
    except ValueError:
        return False

row = ["Central Bank of India", "36.89", "47", "27.41%", "12 Months", "30.99", "12/7/2025"]
print([is_numeric(c) for c in row])
