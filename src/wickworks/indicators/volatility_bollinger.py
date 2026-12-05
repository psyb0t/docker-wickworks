"""Bollinger Bands indicator."""

import pandas as pd
import pandas_ta as ta


def add(df: pd.DataFrame, length: int = 20, std: float = 2.0) -> pd.DataFrame:
    """Add Bollinger Bands columns to the DataFrame."""
    # pandas_ta 0.4.71b0 bbands takes lower_std/upper_std and silently
    # ignores a `std` keyword, so pass the width to both sides. ddof=0: the
    # population deviation, as the bbands output uses.
    bbands = ta.bbands(
        df["close"], length=length, lower_std=float(std), upper_std=float(std), ddof=0
    )
    return pd.concat([df, bbands], axis=1)
