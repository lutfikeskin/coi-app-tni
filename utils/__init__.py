"""Shared utility helpers.

This file makes ``utils`` a regular package.  As a namespace package it lost to
any third-party module named ``utils`` on ``sys.path`` (RapidOCR appends its
own package directory, which contains one).
"""
