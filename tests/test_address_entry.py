import pytest

from address_entry import Address, EntryConfig, normalized


def test_address_strings_and_normalized_exact_match():
    assert Address('01067','Dresden','Hauptstraße','12a').complete
    assert not Address('01067',None,'Hauptstraße','12a').complete
    assert normalized('  DRESDEN ') == normalized('Dresden')
    assert normalized('Dresden Neustadt') != normalized('Dresden')
    assert normalized('Straße') == normalized('STRASSE')


@pytest.mark.parametrize('minimum,maximum',[(499,600),(600,701),(700,500)])
def test_letter_timing_cannot_be_accelerated_beyond_brief(minimum,maximum):
    with pytest.raises(ValueError):
        EntryConfig(letter_delay_min=minimum,letter_delay_max=maximum)
