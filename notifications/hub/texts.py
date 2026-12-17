"""
Message texts: TEXTS[event][group][language] = (title, body) with {{variables}}.

Groups: 'app' (in-app + push), 'whatsapp', 'sms', 'voice'. English is the fallback language.
Rules: no marks, medical or counselling content; the child's FIRST name is allowed; the
school name is always injected as {{school}}. SMS bodies must fit 160 characters after
variable caps (see render.py), so keep them short.
"""

TEXTS = {
    'fee_due_soon': {
        'app': {
            'en': ('Fee due soon', "{{child}}'s fee of Rs {{amount}} is due on {{due_date}}. - {{school}}"),
            'hi': ('फीस जमा करने की तारीख पास है',
                   '{{child}} की Rs {{amount}} फीस {{due_date}} तक जमा करनी है। - {{school}}'),
        },
        'whatsapp': {
            'en': ('Fee due soon',
                   "Update from {{school}}: Dear parent, {{child}}'s school fee of Rs {{amount}} is due on {{due_date}}. "
                   'Please pay on time.'),
            'hi': ('फीस जमा करने की तारीख पास है',
                   'सूचना, {{school}}: प्रिय अभिभावक, {{child}} की स्कूल फीस Rs {{amount}} की अंतिम तारीख {{due_date}} है। '
                   'कृपया समय पर जमा करें।'),
        },
        'sms': {
            'en': ('', "{{school}}: {{child}}'s fee Rs {{amount}} is due on {{due_date}}. Please pay on time."),
            'hi': ('', '{{school}}: {{child}} की फीस Rs {{amount}} {{due_date}} तक जमा करें।'),
        },
    },
    'fee_overdue': {
        'app': {
            'en': ('Fee overdue', "{{child}}'s fee of Rs {{amount}} is {{days_overdue}} days overdue. - {{school}}"),
            'hi': ('फीस बकाया है',
                   '{{child}} की Rs {{amount}} फीस {{days_overdue}} दिन से बकाया है। - {{school}}'),
        },
        'whatsapp': {
            'en': ('Fee overdue',
                   "Update from {{school}}: Dear parent, {{child}}'s school fee of Rs {{amount}} is overdue by {{days_overdue}} days. "
                   'Please pay at the earliest or contact the school office.'),
            'hi': ('फीस बकाया है',
                   'सूचना, {{school}}: प्रिय अभिभावक, {{child}} की स्कूल फीस Rs {{amount}} को {{days_overdue}} दिन से अधिक हो गए हैं। '
                   'कृपया जल्द जमा करें या स्कूल कार्यालय से संपर्क करें।'),
        },
        'sms': {
            'en': ('', "{{school}}: {{child}}'s fee Rs {{amount}} is {{days_overdue}} days overdue. Please pay now."),
            'hi': ('', '{{school}}: {{child}} की फीस Rs {{amount}} {{days_overdue}} दिन से बकाया है। कृपया जमा करें।'),
        },
        'voice': {
            'en': ('', 'Hello. This is {{school}}. The school fee of Rs {{amount}} for {{child}} is overdue by '
                       '{{days_overdue}} days. Please pay at the earliest. Press 1 if you have heard this message.'),
            'hi': ('', 'नमस्कार। यह {{school}} से कॉल है। {{child}} की Rs {{amount}} स्कूल फीस {{days_overdue}} दिन से '
                       'बकाया है। कृपया जल्द जमा करें। संदेश सुनने की पुष्टि के लिए 1 दबाएँ।'),
        },
    },
    'bus_arriving': {
        'app': {
            'en': ('Bus arriving', "The school bus is arriving at {{stop}} for {{child}}. - {{school}}"),
            'hi': ('बस आ रही है', 'स्कूल बस {{child}} के लिए {{stop}} पर पहुँच रही है। - {{school}}'),
        },
        'whatsapp': {
            'en': ('Bus arriving', 'Update from {{school}}: The school bus is arriving at {{stop}} for {{child}}.'),
            'hi': ('बस आ रही है', 'सूचना, {{school}}: स्कूल बस {{child}} के लिए {{stop}} पर पहुँच रही है।'),
        },
        'sms': {
            'en': ('', '{{school}}: bus arriving at {{stop}} for {{child}}.'),
            'hi': ('', '{{school}}: {{child}} की बस {{stop}} पर पहुँच रही है।'),
        },
    },
    'child_absent_no_leave': {
        'app': {
            'en': ('Absence recorded', '{{child}} was marked absent on {{date}} and no leave is on record. '
                                       'Please confirm. - {{school}}'),
            'hi': ('अनुपस्थिति दर्ज हुई', '{{child}} {{date}} को अनुपस्थित दर्ज हुआ/हुई और कोई अवकाश दर्ज नहीं है। '
                                          'कृपया पुष्टि करें। - {{school}}'),
        },
        'whatsapp': {
            'en': ('Absence recorded',
                   'Update from {{school}}: Dear parent, {{child}} was marked absent on {{date}} and we have no leave on record. '
                   'If you know where {{child}} is, please confirm to the school.'),
            'hi': ('अनुपस्थिति दर्ज हुई',
                   'सूचना, {{school}}: प्रिय अभिभावक, {{child}} {{date}} को अनुपस्थित है और हमारे पास कोई अवकाश दर्ज नहीं है। '
                   'यदि आपको पता है कि {{child}} कहाँ है, तो कृपया स्कूल को बताएँ।'),
        },
        'sms': {
            'en': ('', '{{school}}: {{child}} is absent on {{date}}, no leave on record. Please confirm.'),
            'hi': ('', '{{school}}: {{child}} {{date}} को अनुपस्थित है, अवकाश दर्ज नहीं। कृपया पुष्टि करें।'),
        },
        'voice': {
            'en': ('', 'Hello. This is {{school}}. {{child}} was marked absent on {{date}} and we have no leave on '
                       'record. If you know that {{child}} is safe, press 1. To talk to the school, press 2.'),
            'hi': ('', 'नमस्कार। यह {{school}} से कॉल है। {{child}} {{date}} को अनुपस्थित दर्ज हुआ/हुई है और कोई अवकाश '
                       'दर्ज नहीं है। यदि आपको पता है कि {{child}} सुरक्षित है, तो 1 दबाएँ। स्कूल से बात करने के लिए 2 दबाएँ।'),
        },
    },
    'child_absent_with_leave_info': {
        'app': {
            'en': ('Absence recorded', '{{child}} was absent on {{date}}. A leave is on record. - {{school}}'),
            'hi': ('अनुपस्थिति दर्ज हुई', '{{child}} {{date}} को अनुपस्थित था/थी। अवकाश दर्ज है। - {{school}}'),
        },
        'whatsapp': {
            'en': ('Absence recorded', 'Update from {{school}}: Dear parent, {{child}} was absent on {{date}}. A leave is on record.'),
            'hi': ('अनुपस्थिति दर्ज हुई', 'सूचना, {{school}}: प्रिय अभिभावक, {{child}} {{date}} को अनुपस्थित था/थी। अवकाश दर्ज है।'),
        },
        'sms': {
            'en': ('', '{{school}}: {{child}} was absent on {{date}}. Leave is on record.'),
            'hi': ('', '{{school}}: {{child}} {{date}} को अनुपस्थित था/थी। अवकाश दर्ज है।'),
        },
    },
    'circular_published': {
        'app': {
            'en': ('New circular', '{{circular_title}} - {{school}}'),
            'hi': ('नया परिपत्र', '{{circular_title}} - {{school}}'),
        },
    },
    'exam_result_published': {
        'app': {
            'en': ('Results published', 'Results for {{exam_name}} are published for {{child}}. '
                                        'Open the Kaksha app to view. - {{school}}'),
            'hi': ('परिणाम घोषित', '{{child}} के {{exam_name}} के परिणाम घोषित हो गए हैं। '
                                   'देखने के लिए Kaksha ऐप खोलें। - {{school}}'),
        },
    },
    'fee_receipt': {
        'app': {
            'en': ('Payment received', 'Payment of Rs {{amount}} received for {{child}} (receipt {{receipt_no}}). '
                                       '- {{school}}'),
            'hi': ('भुगतान प्राप्त हुआ', '{{child}} के लिए Rs {{amount}} का भुगतान प्राप्त हुआ (रसीद {{receipt_no}})। '
                                         '- {{school}}'),
        },
    },
    'pickup_delay': {
        'app': {
            'en': ('Pickup delayed', "{{child}}'s pickup is running late. Please check with the school. - {{school}}"),
            'hi': ('लेने आने में देरी', '{{child}} को लेने में देरी हो रही है। कृपया स्कूल से संपर्क करें। - {{school}}'),
        },
        'whatsapp': {
            'en': ('Pickup delayed', "Update from {{school}}: {{child}}'s pickup is running late. Please check with the school."),
            'hi': ('लेने आने में देरी', 'सूचना, {{school}}: {{child}} को लेने में देरी हो रही है। कृपया स्कूल से संपर्क करें।'),
        },
        'sms': {
            'en': ('', "{{school}}: {{child}}'s pickup is late. Please contact the school."),
            'hi': ('', '{{school}}: {{child}} को लेने में देरी है। कृपया स्कूल से संपर्क करें।'),
        },
    },
    'emergency_broadcast': {
        'app': {
            'en': ('Emergency alert', 'Emergency at {{school}}: {{message}}'),
            'hi': ('आपातकालीन सूचना', '{{school}} में आपातकाल: {{message}}'),
        },
        'whatsapp': {
            'en': ('Emergency alert', 'Emergency alert from Update from {{school}}: {{message}} Please contact the school.'),
            'hi': ('आपातकालीन सूचना', 'आपातकालीन सूचना, {{school}}: {{message}} कृपया स्कूल से संपर्क करें।'),
        },
        'sms': {
            'en': ('', 'EMERGENCY {{school}}: {{message}}'),
            'hi': ('', 'आपातकाल {{school}}: {{message}}'),
        },
        'voice': {
            'en': ('', 'This is an emergency message from {{school}}. {{message}} Press 1 to confirm you heard this.'),
            'hi': ('', 'यह {{school}} का आपातकालीन संदेश है। {{message}} सुनने की पुष्टि के लिए 1 दबाएँ।'),
        },
    },
}
