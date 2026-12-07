from hamcrest import assert_that, equal_to, is_, none

from api.domains.web_chat.titles import TITLE_MAX_LENGTH, clean_title


def test_a_title_is_the_first_line_without_quotes_label_or_trailing_period():
    assert_that(clean_title('\n  "Weather  in Vilnius."\nMore text'), equal_to("Weather in Vilnius"))
    assert_that(clean_title("Title: **Trip planning**"), equal_to("Trip planning"))


def test_a_long_title_is_cut_and_an_empty_one_is_dropped():
    assert_that(clean_title("word " * 40), equal_to(("word " * 40)[:TITLE_MAX_LENGTH].rstrip() + "…"))
    assert_that(clean_title(' "" \n'), is_(none()))
