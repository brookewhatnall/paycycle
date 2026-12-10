from paycycle.merchants import merchant_key


def test_keys():
    assert merchant_key("  Corner Grocer  ") == "corner grocer"
    assert merchant_key("StreamFlix.com") == "streamflix com"
    assert merchant_key("Cash withdrawal at City Bank 123456") == "cash withdrawal at city bank #"
    assert merchant_key("Rüya Gemüse Kebap") == "rüya gemüse kebap"
    assert merchant_key("RideNow   *Eats") == "ridenow eats"
    assert merchant_key("Metro Transit 12") == "metro transit 12"
