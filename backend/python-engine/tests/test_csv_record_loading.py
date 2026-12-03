from app.api.profile_tables import _load_csv_string, _remove_truly_empty_csv_records


def test_quote_aware_empty_record_filter_preserves_whitespace_and_quoted_blank_lines():
    raw = 'value\n""\n\n   \n"first line\n\nthird line"\n'
    filtered = _remove_truly_empty_csv_records(raw)

    assert filtered == 'value\n""\n   \n"first line\n\nthird line"\n'

    frame = _load_csv_string(raw)
    assert frame["value"].tolist() == ["", "   ", "first line\n\nthird line"]


def test_quote_aware_filter_preserves_delimiters_and_escaped_quotes():
    raw = 'id,description\n1,"say ""hello"""\n\n2,"line one\n\nline three"\n'
    frame = _load_csv_string(raw)

    assert frame.to_dict(orient="records") == [
        {"id": "1", "description": 'say "hello"'},
        {"id": "2", "description": "line one\n\nline three"},
    ]


def test_pandas_c_parser_keeps_whitespace_only_single_column_records():
    tab = chr(9)
    newline = chr(10)
    frame = _load_csv_string("value" + newline + "   " + newline + tab + newline + "text" + newline)
    assert frame["value"].tolist() == ["   ", tab, "text"]

def test_utf8_bom_does_not_break_quoted_header_or_multiline_field_tracking():
    newline = chr(10)
    raw = chr(0xFEFF) + '"value",description' + newline + '1,"first line' + newline + newline + 'third line"' + newline
    frame = _load_csv_string(raw)

    assert frame.columns.tolist() == ["value", "description"]
    assert frame.iloc[0]["description"] == "first line" + newline + newline + "third line"
