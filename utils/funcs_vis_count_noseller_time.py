import pandas as pd
import numpy as np
import sys
import os
import shutil
from datetime import datetime, timedelta

# Add project root to sys.path to import utils
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.funcs_initializer_camconfig_getcamframe import *
import utils.db as db


def backup_db(cwd_path):
    if os.path.exists(os.path.join(cwd_path, 'db_backups')):
        pass
    else:
        os.mkdir(os.path.join(cwd_path, 'db_backups'))

    today = '20' + (datetime.now()).strftime('%y%m%d')

    if os.path.exists(os.path.join(cwd_path, 'db_backups', today)):
        pass
    else:
        try:
            shutil.copytree(os.path.join(cwd_path, 'db'), os.path.join(cwd_path, 'db_backups', today))
        except:
            pass

    if len(os.listdir(os.path.join(cwd_path, 'db_backups'))) > 180:
        oldest_day = os.listdir(os.path.join(cwd_path, 'db_backups'))[0]
        shutil.rmtree(os.path.join(cwd_path, 'db_backups', oldest_day))


def base_columns_hours(cam_name, cwd_path=os.getcwd()):
    camconfig = load_camconfig(cwd_path)
    cam_set = [cam_set for cam_set in camconfig if cam_set['cam_name'] == cam_name][0]
    hour_start = int(cam_set['work_hours'].split(',')[0][1:])
    hour_end = int(cam_set['work_hours'].split(',')[1][:-1])
    int_hours = np.arange(hour_start, hour_end)
    cols = [str(hour) for hour in int_hours]
    cols.insert(0, 'date')
    cols.append('sum')
    cols.append('s')
    return cols, hour_start, hour_end


def short_name(name):
    if name[-1].isdigit():
        name = name[:-1]
    return name


def find_new_shapes(cam_name, last_cam_visitors_day, camconfig, cwd_path=os.getcwd()):
    next_cam_visitors_day = datetime.strptime(last_cam_visitors_day, '%y%m%d') + timedelta(days=1)
    str_next_cam_visitors_day = datetime.strftime(next_cam_visitors_day, '%y%m%d')
    print(str_next_cam_visitors_day)

    if not cam_name[-1].isdigit():
        cam_shapes = db.read_shapes(cam_name, cwd_path)
        cam_shapes = cam_shapes.drop_duplicates(keep='first')
        cam_shapes = cam_shapes.sort_values('origin_file_name')
        cam_shapes = cam_shapes.reset_index(drop=True)
        db.write_shapes(cam_name, cam_shapes, cwd_path, mode='replace')
        cam_shapes['cam_name'] = cam_name
        new_shapes = dt_slice_shape_df(cam_shapes, str_next_cam_visitors_day, str_next_cam_visitors_day)
    else:
        group = [cam_set['cam_name'] for cam_set in camconfig if cam_set['cam_name'][:-1] == cam_name[:-1]]
        new_shapes = pd.DataFrame()
        for cam_name in group:
            cam_shapes = db.read_shapes(cam_name, cwd_path)
            cam_shapes = cam_shapes.drop_duplicates(keep='first')
            cam_shapes = cam_shapes.sort_values('origin_file_name')
            cam_shapes = cam_shapes.reset_index(drop=True)
            db.write_shapes(cam_name, cam_shapes, cwd_path, mode='replace')
            cam_shapes['cam_name'] = cam_name
            cam_new_shapes = dt_slice_shape_df(cam_shapes, str_next_cam_visitors_day, str_next_cam_visitors_day)
            new_shapes = pd.concat([new_shapes, cam_new_shapes])

        new_shapes = new_shapes.sort_values('origin_file_name')
        new_shapes = new_shapes.reset_index(drop=True)

    return new_shapes, str_next_cam_visitors_day


def visitors_counting(cam_name, new_shapes, date, mean_threshold, window_next, step_of_frames=1, cwd_path=os.getcwd()):
    columns, hour_start, hour_end = base_columns_hours(cam_name, cwd_path)
    if len(new_shapes) != 0:
        new_shapes = new_shapes[new_shapes['cam_name'] == cam_name]
        shapes = new_shapes[new_shapes['shape_zone'] == 1]
        if len(shapes) != 0:
            column = ['origin_file_name', 'cam_name']
            shapes = shapes[column].copy()

            shapes['date'] = shapes['origin_file_name'].apply(lambda x: int(x[0:6])).astype('str')
            shapes['hour'] = shapes['origin_file_name'].apply(lambda x: int(x[6:8])).astype('str')

            # Combining people into groups according to their frames and counting them
            df_mto = shapes[shapes.duplicated(subset='origin_file_name', keep=False)]
            df_mto_gr = (df_mto[df_mto.duplicated(subset='origin_file_name', keep=False)]
                         .groupby('origin_file_name')['date'].count())
            df_mto_gr = pd.DataFrame(df_mto_gr)
            df_mto_gr.columns = ['people_num']

            # Connecting group frames with single ones
            df_ones = shapes.drop_duplicates(
                subset='origin_file_name').set_index('origin_file_name')
            df_pc = df_ones.join(df_mto_gr)
            df_pc = df_pc.fillna(1)
            df_pc.reset_index(inplace=True)
            df_pc['people_num'] = df_pc['people_num'].astype('int')

            # Creating a sample of frames according to the time step
            if step_of_frames > 1:
                df_pc = df_pc.copy().iloc[range(0, len(df_pc), step_of_frames)]

            # Creating a quantitative shift to count the change
            # in the number of people from frame to frame
            df_pc['people_lag'] = df_pc['people_num'].shift(1)
            df_pc = df_pc.fillna(1)
            df_pc['people_lag'] = df_pc['people_lag'].astype('int')

            df_pc = df_pc.fillna(1)
            df_pc['people_diff'] = df_pc['people_num'] - df_pc['people_lag']
            df_pc.loc[df_pc['people_diff'] < 0, 'people_diff'] = 0

            def custom_rolling_mean(data, mean_threshold, window_next):
                window = 1
                result = []
                for i in range(len(data)):
                    if i < window:
                        mean = 1
                    else:
                        start = max(i - window, 0)
                        end = i
                        mean = sum(data[start:end]) / (end - start)
                        if mean <= mean_threshold:
                            window = 1
                        else:
                            window = window_next
                    result.append(mean)
                result = result[1:]
                result.append(1)
                return result

            df_pc['people_num_rol'] = custom_rolling_mean(
                df_pc['people_num'], mean_threshold, window_next)
            df_pc['people_lag_rol'] = custom_rolling_mean(
                df_pc['people_lag'], mean_threshold, window_next)

            df_pc = df_pc.fillna(1)
            df_pc['people_diff_rol'] = df_pc['people_num_rol'] - df_pc['people_lag_rol']
            df_pc.loc[df_pc['people_diff_rol'] < 0, 'people_diff_rol'] = 0

            visitors = pd.pivot_table(
                df_pc, values='people_diff_rol', index='date',
                columns='hour', aggfunc='sum', fill_value=0).reset_index()
            visitors.iloc[:, 1:12] = round(visitors.iloc[:, 1:12])
            visitors['sum'] = visitors.iloc[:, 1:12].sum(axis=1)
            visitors['s'] = 'auto'
            visitors.columns.name = None
            visitors['date'] = pd.to_datetime(visitors['date'], format='%y%m%d')

            if len(visitors.columns) < len(columns):
                visitors = pd.DataFrame(visitors, columns=columns).fillna(0)

            int_columns = {c: 'int' for c in visitors.columns[1:-1]}
            visitors = visitors.astype(int_columns)
            visitors['date'] = visitors['date'].astype('str')

        else:
            hour_zero_values = np.zeros((1, hour_end - hour_start + 1), dtype=int)
            visitors = pd.DataFrame(hour_zero_values, columns=columns[1:-1])
            visitors['date'] = datetime.strptime(date, '%y%m%d')
            visitors['date'] = visitors['date'].astype('str')
            visitors['s'] = 'auto'
            visitors = visitors[columns]
    else:
        hour_zero_values = np.zeros((1, hour_end - hour_start + 1), dtype=int)
        visitors = pd.DataFrame(hour_zero_values, columns=columns[1:-1])
        visitors['date'] = datetime.strptime(date, '%y%m%d')
        visitors['date'] = visitors['date'].astype('str')
        visitors['s'] = 'auto'
        visitors = visitors[columns]

    return visitors


def _absence_by_hour(appearance_times, date, hour_start, hour_end,
                     absence_threshold, count_opening_gap=False):
    """Split qualifying absence intervals across their actual clock hours.

    An interval is considered an absence only when its full duration reaches the
    configured threshold.  Once it qualifies, every minute in the interval is
    counted, preserving the historical business rule used by ``noSeller_time``.
    """
    opening_time = datetime.strptime(date + str(hour_start).zfill(2), '%y%m%d%H')
    closing_time = datetime.strptime(date + str(hour_end).zfill(2), '%y%m%d%H')
    minutes_by_hour = {str(hour): 0.0 for hour in range(hour_start, hour_end)}

    intervals = list(zip(appearance_times, appearance_times[1:]))
    if count_opening_gap and appearance_times[0] > opening_time:
        intervals.insert(0, (opening_time, appearance_times[0]))
    if appearance_times[-1] < closing_time:
        intervals.append((appearance_times[-1], closing_time))

    for interval_start, interval_end in intervals:
        duration_minutes = (interval_end - interval_start).total_seconds() / 60
        if duration_minutes < absence_threshold:
            continue

        current = max(interval_start, opening_time)
        bounded_end = min(interval_end, closing_time)
        while current < bounded_end:
            next_hour = current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            part_end = min(next_hour, bounded_end)
            hour = str(current.hour)
            if hour in minutes_by_hour:
                minutes_by_hour[hour] += (part_end - current).total_seconds() / 60
            current = part_end

    return {hour: int(round(minutes)) for hour, minutes in minutes_by_hour.items()}


def noSeller_time(cam_name, new_shapes, date, absence_threshold=10, cwd_path=os.getcwd()):
    # Get the standard hours for the specific outlet camera
    columns, hour_start, hour_end = base_columns_hours(cam_name, cwd_path)
    columns = columns[:-1]  # Drop 's' ('source') column

    if len(new_shapes) != 0:
        shapes = new_shapes[new_shapes['shape_zone'] == 1]

        if len(shapes) != 0:
            # Use only the photo name as data
            column = ['origin_file_name']
            shapes = shapes[column].copy()

            # Get photos with people
            df_ones = shapes.drop_duplicates(subset='origin_file_name').copy()
            df_ones['dt'] = df_ones['origin_file_name'].apply(
                lambda x: datetime.strptime(x[:12], '%y%m%d%H%M%S'))

            # handle morning lateness
            # determine the store opening time
            opening_time = datetime.strptime(date + str(hour_start).zfill(2), '%y%m%d%H')

            # find the first appearance of the seller
            first_appearance = df_ones['dt'].min()

            # count real detections (excluding auto_insert)
            real_detections = len(df_ones[df_ones['origin_file_name'] != 'auto_insert'])

            # Preserve the established opening rule: with detections in the
            # opening hour, lateness is counted only for a sufficiently observed
            # day; if the whole opening hour is empty, count from opening.
            count_opening_gap = (
                first_appearance.hour > hour_start or
                (real_detections >= 5 and first_appearance <= opening_time + timedelta(hours=1))
            )
            hourly_absence = _absence_by_hour(
                sorted(df_ones['dt'].tolist()), date, hour_start, hour_end,
                absence_threshold, count_opening_gap=count_opening_gap)
            full_no_seller_time = pd.DataFrame([hourly_absence])
            full_no_seller_time.insert(0, 'date', datetime.strptime(date, '%y%m%d'))
            full_no_seller_time['sum'] = full_no_seller_time[
                [str(hour) for hour in range(hour_start, hour_end)]].sum(axis=1)
            full_no_seller_time.columns.name = None

            # Use the integer type for better human understanding
            int_columns = {c: 'int' for c in full_no_seller_time.columns if c != 'date'}
            full_no_seller_time = full_no_seller_time.astype(int_columns)

        else:
            # If there is no data for the day, then create a row filled with zeros
            hour_60_values = np.full(hour_end - hour_start, 60)
            hour_60_values = np.append(hour_60_values, np.sum(hour_60_values))

            length = len(hour_60_values)
            full_no_seller_time = pd.DataFrame(data=hour_60_values.reshape(1, length), columns=columns[1:])
            full_no_seller_time['date'] = datetime.strptime(date, '%y%m%d')
            full_no_seller_time = full_no_seller_time[columns]
    else:
        # If there is no data for the day, then create a row filled with zeros
        hour_60_values = np.full(hour_end - hour_start, 60)
        hour_60_values = np.append(hour_60_values, np.sum(hour_60_values))

        length = len(hour_60_values)
        full_no_seller_time = pd.DataFrame(data=hour_60_values.reshape(1, length), columns=columns[1:])
        full_no_seller_time['date'] = datetime.strptime(date, '%y%m%d')
        full_no_seller_time = full_no_seller_time[columns]

    return full_no_seller_time


def add_photos_to_noSeller(noSeller_time_cam, ip_cam_data_path):
    noSeller_time_cam['photos'] = 0

    def get_day_photos(row):
        day = ''.join(str(row['date'])[:10].split('-'))
        day_photo_path = os.path.join(ip_cam_data_path, day)
        return len([p for p in os.listdir(day_photo_path)])

    noSeller_time_cam['photos'] = noSeller_time_cam.apply(get_day_photos, axis=1)
    return noSeller_time_cam


def vis_count_noseller_pipeline(cam_name, ip_cam_data_path, cwd_path=os.getcwd()):
    print(f'{short_name(cam_name)} camera visitors_counting and noSeller algorithms in processing')

    camconfig = load_camconfig(cwd_path)
    cam_set = [cam_set for cam_set in camconfig if cam_set['cam_name'] == cam_name][0]
    mean_threshold = int(cam_set['vis_count_alg'].split(',')[0][1:])
    window_next = int(cam_set['vis_count_alg'].split(',')[1][1:-1])

    cam_visitors = db.read_visitors(short_name(cam_name), cwd_path)
    if not cam_visitors.empty:
        last_cam_visitors_day = ''.join(cam_visitors['date'].iloc[-1][2:].split('-'))
    else:
        cam_shapes = db.read_shapes(cam_name, cwd_path)
        last_cam_visitors_day = cam_shapes.iloc[0]['origin_file_name'][:6]
        last_cam_visitors_day = datetime.strptime(last_cam_visitors_day, '%y%m%d') - timedelta(days=1)
        last_cam_visitors_day = datetime.strftime(last_cam_visitors_day, '%y%m%d')

    new_shapes, date = find_new_shapes(cam_name, last_cam_visitors_day, camconfig, cwd_path)
    last_day_processed_imgs = load_last_day_processed_imgs(cam_name, cwd_path)
    if len(last_day_processed_imgs) != 0:
        last_seen_day = last_day_processed_imgs[0][:6]
    else:
        last_seen_day = '000101'

    if last_seen_day == date:
        visitors_pvt_cam = visitors_counting(cam_name, new_shapes, date,
                                             mean_threshold=mean_threshold,
                                             window_next=window_next,
                                             cwd_path=cwd_path)

        noSeller_time_cam = noSeller_time(cam_name, new_shapes, date, absence_threshold=10, cwd_path=cwd_path)
        noSeller_time_cam = add_photos_to_noSeller(noSeller_time_cam, ip_cam_data_path)

        db.write_visitors(short_name(cam_name), visitors_pvt_cam, cwd_path, mode='append')

        db.write_no_seller(short_name(cam_name), noSeller_time_cam, cwd_path, mode='append')

        db.export_dashboard_csv(cwd_path)

        # Weekly visitor forecast: cheap in-process gate, then launch the
        # dedicated forecast venv (subprocess) only when a full week closed.
        from utils.funcs_visitor_forecast import should_run_forecast, launch_visitor_forecast
        if should_run_forecast(cwd_path):
            launch_visitor_forecast(cwd_path)


def update_visitors(cam_name, date_start, date_end, cwd_path):
    if not cam_name[-1].isdigit() or cam_name[-1] == '1':
        # visitors_counting algorithm works only with days
        day_start = date_start[:6]
        day_end = date_end[:6]

        camconfig = load_camconfig(cwd_path)
        cam_set = [cam_set for cam_set in camconfig if cam_set['cam_name'] == cam_name][0]
        cur_params = tuple(map(int, cam_set['vis_count_alg'].strip('()').split(', ')))
        mean_threshold, window_next = cur_params

        cam_shapes = db.read_shapes(cam_name, cwd_path)
        slice_cam_shapes = dt_slice_shape_df(cam_shapes, day_start, day_end)

        new_cam_visitors = pd.DataFrame()
        slice_days = slice_cam_shapes['origin_file_name'].apply(lambda x: x[:6]).unique()
        for day in slice_days:
            day_shapes = dt_slice_shape_df(slice_cam_shapes, day, day)
            day_shapes['cam_name'] = cam_name
            day_visitors = visitors_counting(cam_name, day_shapes, day,
                                             mean_threshold, window_next, cwd_path=cwd_path)
            new_cam_visitors = pd.concat([new_cam_visitors, day_visitors])

        cam_visitors = db.read_visitors(short_name(cam_name), cwd_path)
        cam_visitors = cam_visitors.sort_values('date')
        cam_visitors = cam_visitors.reset_index(drop=True)

        if len(new_cam_visitors) != 0:
            cam_visitors.set_index('date', inplace=True)
            new_cam_visitors.set_index('date', inplace=True)
            auto_cam_visitors = cam_visitors[cam_visitors['s'] != 'real'].copy()

            # find indices present in new_cam_visitors but missing in auto_cam_visitors
            missing_indices = new_cam_visitors.index.difference(auto_cam_visitors.index)
            if not missing_indices.empty:
                # append missing rows to auto_cam_visitors
                missing_rows = new_cam_visitors.loc[missing_indices]
                auto_cam_visitors = pd.concat([auto_cam_visitors, missing_rows])

            auto_cam_visitors.update(new_cam_visitors)
            cam_visitors.update(auto_cam_visitors)
            cam_visitors.reset_index(inplace=True)
            db.write_visitors(short_name(cam_name), cam_visitors, cwd_path, mode='replace')
        else:
            hour_start = int(cam_set['work_hours'].strip('()').split(', ')[0])
            hour_end = int(cam_set['work_hours'].strip('()').split(', ')[1])
            dt_date_start = datetime.strptime(day_start, '%y%m%d')
            dt_date_end = datetime.strptime(day_end, '%y%m%d')

            dt_delta = dt_date_end - dt_date_start
            dt_days_range = []
            for i in range(dt_delta.days + 1):
                dt_day = dt_date_start + timedelta(days=i)
                dt_days_range.append(dt_day)

            zero_date = pd.DataFrame({'date': dt_days_range})
            zero_hours_sum = pd.DataFrame(np.zeros((len(dt_days_range), hour_end - hour_start + 1), dtype=int),
                                          columns=cam_visitors.columns[1:-1])
            zero_visitors = pd.concat([zero_date, zero_hours_sum], axis=1)
            zero_visitors['date'] = zero_visitors['date'].astype('str')
            zero_visitors['s'] = 'auto'

            cam_visitors.set_index('date', inplace=True)
            zero_visitors.set_index('date', inplace=True)
            auto_cam_visitors = cam_visitors[cam_visitors['s'] != 'real'].copy()
            auto_cam_visitors.update(zero_visitors)
            cam_visitors.update(auto_cam_visitors)
            cam_visitors.reset_index(inplace=True)
            db.write_visitors(short_name(cam_name), cam_visitors, cwd_path, mode='replace')
